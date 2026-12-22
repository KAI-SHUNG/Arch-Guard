#!/usr/bin/env python3
"""arch_check — 语言无关的架构守卫（Python / Go / Rust / C/C++ / TS·JS）。

规则编号与 .arch/ARCHITECTURE.md 一致：
  D1 分层依赖    D2 跨模块访问    D3 层内禁用库    D4 模块循环依赖
  N1 禁用命名    S1 文件过长      Q1 检查抑制注释

用法：
  python .arch/arch_check.py                     # 全量检查
  python .arch/arch_check.py --changed HEAD      # 只检查相对 HEAD 改动/新增的文件（跳过 D4）
  python .arch/arch_check.py --explain path/x.rs # 打印文件所属层及其依赖的解析结果
退出码：0 通过 / 1 存在 error / 2 配置或环境错误
"""
from __future__ import annotations

import argparse
import bisect
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    sys.exit("arch_check 需要 Python 3.11+（tomllib）")

LANG_BY_EXT = {
    ".py": "py", ".go": "go", ".rs": "rs",
    ".c": "cpp", ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".h": "cpp", ".hh": "cpp", ".hpp": "cpp",
    ".ts": "ts", ".tsx": "ts", ".js": "ts", ".jsx": "ts", ".mjs": "ts", ".cjs": "ts",
    ".vue": "ts", ".svelte": "ts",
}

HINTS = {
    "D1": "内层不能依赖外层。需要外层能力时：在 domain/ports 定义接口 → infra 实现 → facade/apps 注入（SPEC §3）。",
    "D2": "跨模块只能由 infra 或 api 引用对方 facade。domain 或 usecases 需要外部能力时，在本模块 domain/ports 定义端口，由 infra 适配器调用对方 facade（SPEC §5）。前端 feature 之间禁止互相 import，共享部分下沉到 shared（SPEC §9）。",
    "D3": "该层禁止直接使用 IO/框架库。把这段代码移到 infra，并通过 domain/ports 端口访问（SPEC §2、§4）。",
    "D4": "模块间存在循环依赖。改用领域事件解耦，或把共同部分抽成新模块（SPEC §5）。",
    "N1": "禁止模糊命名。按 SPEC §6 后缀词典重命名，并按动词拆分职责。",
    "S1": "文件过长，说明承担了多个职责，按职责拆分（SPEC §6）。",
    "Q1": "禁止新增检查抑制注释。修复根因；确需例外，请求人类批准（SPEC §8 X2）。",
}


@dataclass
class Finding:
    rule: str
    path: str
    line: int
    msg: str
    level: str = "error"

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.level}[{self.rule}] {self.msg}\n    修复：{HINTS[self.rule]}"


# ---------------------------------------------------------------- glob → regex
def _glob(pat: str) -> str:
    out, i = [], 0
    while i < len(pat):
        if pat.startswith("{module}", i):
            out.append(r"(?P<module>[^/]+)")
            i += 8
        elif pat[i] == "{":
            j = pat.index("}", i)
            out.append("(?:" + "|".join(_glob(a) for a in pat[i + 1:j].split(",")) + ")")
            i = j + 1
        elif pat.startswith("/**", i):
            out.append(r"(?:/.*)?")
            i += 3
        elif pat.startswith("**/", i):
            out.append(r"(?:.*/)?")
            i += 3
        elif pat.startswith("**", i):
            out.append(r".*")
            i += 2
        elif pat[i] == "*":
            out.append(r"[^/]*")
            i += 1
        else:
            out.append(re.escape(pat[i]))
            i += 1
    return "".join(out)


def compile_globs(patterns: list[str]) -> list[re.Pattern]:
    return [re.compile("^" + _glob(p) + "$") for p in patterns]


def matches_any(regs: list[re.Pattern], rel: str) -> bool:
    return any(r.match(rel) for r in regs)


# ---------------------------------------------------------------- import extraction
PY_FROM = re.compile(r"^\s*from\s+(\.*[\w.]*)\s+import\s+(.+)")
PY_IMPORT = re.compile(r"^\s*import\s+(.+)")
GO_SINGLE = re.compile(r'^\s*import\s+(?:[\w.]+\s+)?"([^"]+)"')
GO_LINE = re.compile(r'^\s*(?:[\w.]+\s+)?"([^"]+)"')
CPP_INC = re.compile(r'^\s*#\s*include\s*[<"]([^>"]+)[>"]')
TS_IMP = re.compile(r"""(?:\bfrom\s+|\bimport\s+|\brequire\s*\(\s*|\bimport\s*\(\s*)['"]([^'"]+)['"]""")
RS_USE = re.compile(r"\buse\s+([^;]+);")
RS_PATH = re.compile(r"\b((?:crate|super|self|[a-z_][a-z0-9_]*)(?:::[A-Za-z_]\w*)+)")
IDENT = re.compile(r"^[\w.]+$")


def _rs_expand(tree: str) -> list[str]:
    tree = re.sub(r"\s+as\s+\w+", "", tree)
    tree = re.sub(r"\s+", "", tree)
    if "{" not in tree:
        return [tree.removesuffix("::*")]
    i = tree.index("{")
    prefix, inner = tree[:i], tree[i + 1:tree.rindex("}")]
    parts, depth, cur = [], 0, ""
    for ch in inner:
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
            continue
        depth += (ch == "{") - (ch == "}")
        cur += ch
    parts.append(cur)
    res = []
    for p in filter(None, parts):
        if p == "self":
            res.append(prefix.removesuffix("::"))
        else:
            res += [prefix + q for q in _rs_expand(p)]
    return res


def _extract_rs(text: str) -> list[tuple[int, str]]:
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group().count("\n"), text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    starts = [0] + [m.end() for m in re.finditer("\n", text)]

    def line_of(idx: int) -> int:
        return bisect.bisect_right(starts, idx)

    out, spans = [], []
    for m in RS_USE.finditer(text):
        spans.append((m.start(), m.end()))
        out += [(line_of(m.start()), p) for p in _rs_expand(m.group(1))]
    for m in RS_PATH.finditer(text):
        if not any(a <= m.start() < b for a, b in spans):
            out.append((line_of(m.start()), m.group(1)))
    return out


def _extract_py(n: int, line: str) -> list[tuple[int, str]]:
    if m := PY_FROM.match(line):
        mod, names = m.group(1), m.group(2).split("#")[0]
        if mod.strip("."):
            return [(n, mod)]
        toks = [p.split()[0].strip("()\\") for p in names.split(",") if p.split()]
        return [(n, mod + t) for t in toks if t and IDENT.match(t)]
    if m := PY_IMPORT.match(line):
        toks = [p.split()[0] for p in m.group(1).split("#")[0].split(",") if p.split()]
        return [(n, t) for t in toks if IDENT.match(t)]
    return []


def extract(lang: str, text: str) -> list[tuple[int, str]]:
    if lang == "rs":
        return _extract_rs(text)
    out: list[tuple[int, str]] = []
    go_block = False
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if lang == "py":
            if not s.startswith("#"):
                out += _extract_py(n, line)
        elif lang == "go":
            if s.startswith("//"):
                continue
            if go_block:
                if s.startswith(")"):
                    go_block = False
                elif m := GO_LINE.match(line):
                    out.append((n, m.group(1)))
            elif re.match(r"^import\s*\(", s):
                go_block = ")" not in s
            elif m := GO_SINGLE.match(line):
                out.append((n, m.group(1)))
        elif lang == "cpp":
            if m := CPP_INC.match(line):
                out.append((n, m.group(1)))
        elif lang == "ts" and not s.startswith("//"):
            out += [(n, m.group(1)) for m in TS_IMP.finditer(line)]
    return out


# ---------------------------------------------------------------- resolution
class Resolver:
    def __init__(self, root: Path, cfg: dict, all_files: list[Path]):
        self.root = root
        r = cfg.get("resolve", {})
        self.py_roots = [root / p for p in r.get("python_roots", ["", "src"])]
        self.cpp_roots = [root / p for p in r.get("cpp_include_roots", ["", "include", "src"])]
        self.ts_aliases: dict[str, str] = r.get("ts_aliases", {})
        self.go_mods = self._go_modules(all_files)
        self.rs_crates = self._rust_crates(all_files)
        self._crate_src_cache: dict[Path, Path | None] = {}

    def rel(self, p: Path) -> str | None:
        try:
            r = os.path.relpath(os.path.normpath(str(p)), self.root)
        except ValueError:
            return None
        r = r.replace(os.sep, "/")
        return None if r.startswith("..") else ("" if r == "." else r)

    def _go_modules(self, files: list[Path]) -> list[tuple[str, Path]]:
        mods = []
        for f in files:
            if f.name == "go.mod":
                for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.startswith("module "):
                        mods.append((line.split()[1], f.parent))
                        break
        return sorted(mods, key=lambda x: -len(x[0]))

    def _rust_crates(self, files: list[Path]) -> dict[str, Path]:
        crates = {}
        for f in files:
            if f.name == "Cargo.toml":
                try:
                    name = tomllib.loads(f.read_text(encoding="utf-8")).get("package", {}).get("name")
                except (tomllib.TOMLDecodeError, OSError):
                    continue
                if name:
                    crates[name.replace("-", "_")] = f.parent / "src"
        return crates

    def _longest(self, base: Path, parts: list[str], exts: tuple[str, ...]) -> str | None:
        for i in range(len(parts), 0, -1):
            p = base.joinpath(*parts[:i])
            if p.is_dir() or any(p.with_name(p.name + e).is_file() for e in exts):
                return self.rel(p)
        return None

    def _crate_src(self, file: Path) -> Path | None:
        d = file.parent
        if d in self._crate_src_cache:
            return self._crate_src_cache[d]
        cur, found = d, None
        while True:
            if (cur / "Cargo.toml").is_file():
                found = cur / "src"
                break
            if cur == self.root or cur.parent == cur:
                break
            cur = cur.parent
        self._crate_src_cache[d] = found
        return found

    def resolve(self, lang: str, raw: str, file: Path) -> str | None:
        return getattr(self, "_" + lang)(raw, file)

    def _py(self, raw: str, file: Path) -> str | None:
        dots = len(raw) - len(raw.lstrip("."))
        parts = [x for x in raw[dots:].split(".") if x]
        if dots:
            base = file.parent
            for _ in range(dots - 1):
                base = base.parent
            return self._longest(base, parts, (".py",)) if parts else self.rel(base)
        for b in self.py_roots:
            if (r := self._longest(b, parts, (".py",))) is not None:
                return r
        return None

    def _go(self, raw: str, file: Path) -> str | None:
        for mod, d in self.go_mods:
            if raw == mod or raw.startswith(mod + "/"):
                return self.rel(d / raw[len(mod):].lstrip("/"))
        return None

    def _rs(self, raw: str, file: Path) -> str | None:
        parts = raw.split("::")
        head = parts[0]
        if head == "crate":
            src = self._crate_src(file)
            return self._longest(src, parts[1:], (".rs",)) if src else None
        if head in ("self", "super"):
            d = file.parent if file.name in ("mod.rs", "lib.rs", "main.rs") else file.parent / file.stem
            while parts and parts[0] == "super":
                d, parts = d.parent, parts[1:]
            if parts and parts[0] == "self":
                parts = parts[1:]
            return self._longest(d, parts, (".rs",))
        if head in self.rs_crates:
            base = self.rs_crates[head]
            return self._longest(base, parts[1:], (".rs",)) or self.rel(base)
        return None

    def _cpp(self, raw: str, file: Path) -> str | None:
        for b in [file.parent, *self.cpp_roots]:
            if (b / raw).is_file():
                return self.rel(b / raw)
        return None

    def _ts(self, raw: str, file: Path) -> str | None:
        if raw.startswith("."):
            return self.rel(file.parent / raw)
        for alias, target in self.ts_aliases.items():
            if raw.startswith(alias):
                return self.rel(self.root / (target + raw[len(alias):]))
        return None


# ---------------------------------------------------------------- checker
class ConfigError(Exception):
    pass


class Checker:
    def __init__(self, root: Path, cfg: dict):
        self.root = root
        scan = cfg.get("scan", {})
        self.exclude_dirs = set(scan.get("exclude_dirs", []))
        self.exclude_files = compile_globs(scan.get("exclude_files", []))
        self.test_res = compile_globs(scan.get("test_globs", []))
        self.layers = [(l["name"], compile_globs(l["paths"])) for l in cfg.get("layers", [])]
        names = {n for n, _ in self.layers}
        self.allow: dict[str, list[str]] = cfg.get("allow", {})
        for src, tgts in self.allow.items():
            unknown = [t for t in [src, *tgts] if t != "*" and t not in names]
            if unknown:
                raise ConfigError(f"[allow] 引用了未定义的层：{unknown}")
        cm = cfg.get("cross_module", {})
        self.cm_sources = set(cm.get("sources", []))
        self.cm_targets = set(cm.get("targets", []))
        groups = cfg.get("import_groups", {})
        self.forbid = {
            layer: [x for item in items for x in (groups.get(item[1:], []) if item.startswith("@") else [item])]
            for layer, items in cfg.get("forbid_imports", {}).items()
        }
        nm = cfg.get("naming", {})
        self.naming_scope = compile_globs(nm.get("scope", []))
        self.banned_stem = re.compile(nm["banned_file_stem"]) if nm.get("banned_file_stem") else None
        self.banned_type = re.compile(nm["banned_type"]) if nm.get("banned_type") else None
        sz = cfg.get("size", {})
        self.max_lines = sz.get("max_file_lines", 0)
        self.size_scope = compile_globs(sz.get("scope", ["**"]))
        sp = cfg.get("suppressions", {})
        self.sup_level = sp.get("level", "off")
        self.sup_re = re.compile(sp["pattern"]) if sp.get("pattern") else None
        self.sup_allow = compile_globs(sp.get("allow_files", []))
        self.cfg = cfg

    def walk(self) -> list[Path]:
        files = []
        for d, dirs, fs in os.walk(self.root):
            dirs[:] = [x for x in dirs if x not in self.exclude_dirs]
            files += [Path(d) / f for f in fs]
        return files

    def classify(self, rel: str) -> tuple[str, str | None] | None:
        for name, regs in self.layers:
            for r in regs:
                if m := r.match(rel):
                    mod = rel[: m.end("module")] if "module" in m.groupdict() else None
                    return name, mod
        return None

    def run(self, changed: set[str] | None, explain: str | None) -> list[Finding]:
        all_files = self.walk()
        resolver = Resolver(self.root, self.cfg, all_files)
        findings: list[Finding] = []
        edges: dict[str, dict[str, tuple[str, int]]] = {}
        for f in all_files:
            lang = LANG_BY_EXT.get(f.suffix.lower())
            rel = resolver.rel(f)
            if not lang or rel is None or matches_any(self.exclude_files, rel) or (changed is not None and rel not in changed):
                continue
            if explain and rel != explain.replace("\\", "/"):
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
            findings += self.check_file(f, rel, lang, text, resolver, edges, explain is not None)
        if changed is None and explain is None:
            findings += self.check_cycles(edges)
        return findings

    def check_file(self, f, rel, lang, text, resolver, edges, explain) -> list[Finding]:
        out: list[Finding] = []
        is_test = matches_any(self.test_res, rel)
        lines = text.splitlines()
        if not is_test:
            out += self.check_text_rules(f, rel, lines)
        src = self.classify(rel)
        if explain:
            print(f"{rel}: 层={src[0] if src else '未归类'} 模块={src[1] if src else '-'} 测试文件={is_test}")
        if src is None:
            return out
        s_layer, s_mod = src
        for n, raw in extract(lang, text):
            if not is_test:
                for p in self.forbid.get(s_layer, []):
                    if raw == p or raw.startswith((p + "/", p + ".", p + "::")):
                        out.append(Finding("D3", rel, n, f"{s_layer} 层禁止使用 `{raw}`"))
            tgt_rel = resolver.resolve(lang, raw, f)
            tgt = self.classify(tgt_rel) if tgt_rel else None
            if explain:
                print(f"  L{n}: {raw} → {tgt_rel or '外部'} → {tgt[0] if tgt else '-'}")
            if tgt is None:
                continue
            t_layer, t_mod = tgt
            if s_mod and t_mod and s_mod != t_mod:
                edges.setdefault(s_mod, {}).setdefault(t_mod, (rel, n))
                if not (t_layer in self.cm_targets and s_layer in self.cm_sources):
                    out.append(Finding("D2", rel, n, f"{s_mod}/{s_layer} 不得访问 {t_mod}/{t_layer}"))
                continue
            if is_test or t_layer == s_layer:
                continue
            allowed = self.allow.get(s_layer, [])
            if "*" not in allowed and t_layer not in allowed:
                out.append(Finding("D1", rel, n, f"{s_layer} → {t_layer} 不允许（`{raw}`）"))
        return out

    def check_text_rules(self, f: Path, rel: str, lines: list[str]) -> list[Finding]:
        out = []
        if self.max_lines and matches_any(self.size_scope, rel):
            n = sum(1 for x in lines if x.strip())
            if n > self.max_lines:
                out.append(Finding("S1", rel, 1, f"{n} 个非空行 > 上限 {self.max_lines}"))
        if matches_any(self.naming_scope, rel):
            if self.banned_stem and self.banned_stem.search(f.stem):
                out.append(Finding("N1", rel, 1, f"文件名 `{f.name}` 使用了禁用词"))
            if self.banned_type:
                for i, line in enumerate(lines, 1):
                    if m := self.banned_type.search(line):
                        out.append(Finding("N1", rel, i, f"类型名 `{m.group(0)}` 使用了禁用词"))
        if self.sup_re and self.sup_level != "off" and not matches_any(self.sup_allow, rel):
            for i, line in enumerate(lines, 1):
                if self.sup_re.search(line):
                    out.append(Finding("Q1", rel, i, f"抑制注释：`{line.strip()[:60]}`", self.sup_level))
        return out

    @staticmethod
    def check_cycles(edges: dict[str, dict[str, tuple[str, int]]]) -> list[Finding]:
        index: dict[str, int] = {}
        low: dict[str, int] = {}
        stack: list[str] = []
        on: set[str] = set()
        comps: list[list[str]] = []

        def strong(v: str) -> None:
            index[v] = low[v] = len(index)
            stack.append(v)
            on.add(v)
            for w in edges.get(v, {}):
                if w not in index:
                    strong(w)
                    low[v] = min(low[v], low[w])
                elif w in on:
                    low[v] = min(low[v], index[w])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1:
                    comps.append(sorted(comp))

        for v in list(edges):
            if v not in index:
                strong(v)
        out = []
        for comp in comps:
            a = comp[0]
            b = next(t for t in edges[a] if t in comp)
            path, line = edges[a][b]
            out.append(Finding("D4", path, line, "模块循环：" + " ↔ ".join(comp)))
        return out


def git_changed(root: Path, base: str) -> set[str] | None:
    try:
        diff = subprocess.check_output(["git", "diff", "--name-only", "-z", "--relative", base, "--", "."], cwd=root)
        new = subprocess.check_output(["git", "ls-files", "--others", "--exclude-standard", "-z"], cwd=root)
    except (OSError, subprocess.CalledProcessError):
        return None
    return {os.fsdecode(x) for x in (diff + new).split(b"\0") if x}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="架构守卫（规则见 .arch/ARCHITECTURE.md）")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--config")
    ap.add_argument("--changed", metavar="BASE", help="只检查相对 BASE 改动/新增的文件")
    ap.add_argument("--explain", metavar="FILE", help="打印某文件的层归属与依赖解析")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    cfg_path = Path(a.config) if a.config else root / ".arch" / "architecture.toml"
    try:
        checker = Checker(root, tomllib.loads(cfg_path.read_text(encoding="utf-8")))
    except (OSError, tomllib.TOMLDecodeError, ConfigError, KeyError, re.error) as e:
        print(f"arch_check: 配置错误 {cfg_path}: {e}", file=sys.stderr)
        return 2
    changed = None
    if a.changed:
        changed = git_changed(root, a.changed)
        if changed is None:
            print("arch_check: git 不可用，改为全量检查", file=sys.stderr)
    findings = checker.run(changed, a.explain)
    if a.explain:
        for x in findings:
            print(x)
        return 0
    for x in sorted(findings, key=lambda x: (x.path, x.line, x.rule)):
        print(x)
    errors = sum(x.level == "error" for x in findings)
    warns = len(findings) - errors
    print(f"\narch_check: {errors} 个错误，{warns} 个警告" if findings else "arch_check: 通过 ✓")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
