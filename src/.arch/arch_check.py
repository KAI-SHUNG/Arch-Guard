#!/usr/bin/env python3
"""arch_check — Rust Workspace 模块化单体架构守卫（Python 3.11+ 标准库）。

用法：
  python .arch/arch_check.py                      # 全量检查
  python .arch/arch_check.py --changed HEAD       # 增量检查（跳过模块环）
  python .arch/arch_check.py --explain <file.rs>  # 查看文件归属与导入解析
  python .arch/arch_check.py --design             # 校验 components.mmd 与 spec-map.toml
  python .arch/arch_check.py --review-brief       # 输出本轮改动的精准设计切片与审查简报
退出码：0 通过 / 1 存在错误 / 2 配置错误
"""
from __future__ import annotations

import argparse
import bisect
import copy
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit("arch_check 需要 Python 3.11+")
import tomllib

import spec_brief
import uml

# ---------------------------------------------------------------- built-in Rust defaults
DEFAULT_CONFIG = {
    "uml": {"required": False},
    "review": {"enabled": True, "max_chars": 12000},
    "rules": {
        "dependencies": "error",
        "cross_module": "error",
        "forbidden_imports": "error",
        "cycles": "error",
        "file_lines": "error",
        "suppressions": "error",
    },
    "limits": {"file_lines": 400},
    "scan": {"exclude": []},
    "gate": {"commands": [], "max_retries": 3, "timeout": 540},
    "protection": {"committed_tests": True, "additional_paths": [], "allow_protected_changes": False},
}

RULE_KEYS = {
    "Depend.Layer": "dependencies",
    "Depend.CrossModule": "cross_module",
    "Depend.ForbiddenImport": "forbidden_imports",
    "Depend.Cycle": "cycles",
    "Size.FileLines": "file_lines",
    "Lint.NoSuppression": "suppressions",
}
EXCLUDE_DIRS = {".git", ".arch", "target", "migrations", "config"}
LAYERS = {"domain", "usecases", "infra", "api"}
ALLOW = {
    "protocol": [],
    "kernel": [],
    "platform": ["kernel"],
    "domain": ["kernel"],
    "usecases": ["domain", "kernel"],
    "infra": ["domain", "kernel", "platform", "protocol"],
    "api": ["usecases", "domain", "kernel", "platform", "protocol"],
    "module": ["kernel", "platform", "protocol", "facade"],
    "facade": ["domain", "usecases", "infra", "api", "module", "kernel", "platform", "protocol"],
    "apps": ["*"],
}
IO_CRATES = (
    "std::fs", "std::net", "std::process", "std::env",
    "sqlx", "diesel", "sea_orm", "reqwest", "hyper", "axum", "actix_web", "tonic", "redis", "rusqlite",
)
ASYNC_RUNTIMES = ("tokio", "async_std", "smol")
FORBID_IMPORTS = {"domain": IO_CRATES + ASYNC_RUNTIMES, "usecases": IO_CRATES}

HINTS = {
    "Depend.Layer": "内层不能依赖外层：在 domain/ports 定义 trait，由 infra 实现、lib.rs/apps 注入（§3）。",
    "Depend.CrossModule": "跨模块只允许 infra/api/facade 访问目标模块的 lib.rs 公开导出，禁止伸入内部层（§5）。",
    "Depend.ForbiddenImport": "该层禁止使用 IO、框架或异步运行时，请下沉到 infra 并通过 trait 注入（§2、§4）。",
    "Depend.Cycle": "模块间存在循环依赖：改用领域事件解耦，或抽离公共领域模块（§5）。",
    "Size.FileLines": "单文件非空行超过上限，按职责拆分文件（§6）。",
    "Lint.NoSuppression": "禁止在生产代码使用 #[allow(...)] 跳过检查，请修复根因（§7）。",
    "Layout.NoNestedLayer": "模块内禁止层目录嵌套（§1）。",
    "Diagram.Component": "请核对 architecture/components.mmd 与 .arch/UML.md。",
}


@dataclass
class Finding:
    rule: str
    path: str
    line: int
    msg: str
    level: str = "error"

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.level}[{self.rule}] {self.msg}\n    {HINTS[self.rule]}"


# ---------------------------------------------------------------- config & glob helpers
def _glob(pat: str) -> str:
    out, i = [], 0
    while i < len(pat):
        if pat.startswith("/**", i):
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
    return [re.compile("^" + _glob(p.rstrip("/") + "/**" if p.endswith("/") else p) + "$") for p in patterns]


def matches_any(regs: list[re.Pattern], rel: str) -> bool:
    return any(r.match(rel) for r in regs)


def parse_config(text: str, source: str = "config.toml") -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if text.strip():
        try:
            raw = tomllib.loads(text.lstrip("\ufeff"))
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"{source}: {exc}") from exc
        for sec, values in raw.items():
            if sec not in cfg or not isinstance(values, dict):
                raise ValueError(f"{source}: 未知配置节 [{sec}]")
            for k, v in values.items():
                if k not in cfg[sec]:
                    raise ValueError(f"{source}: 未知配置项 {sec}.{k}")
                if type(v) is not type(cfg[sec][k]):
                    raise ValueError(f"{source}: {sec}.{k} 类型错误，应为 {type(cfg[sec][k]).__name__}")
                cfg[sec][k] = v
    for k, lv in cfg["rules"].items():
        if lv not in ("error", "warn", "off"):
            raise ValueError(f"rules.{k} 应为 error、warn 或 off")
    if cfg["limits"]["file_lines"] < 1:
        raise ValueError("limits.file_lines 必须是正整数")
    if cfg["review"]["max_chars"] < 1000:
        raise ValueError("review.max_chars 须 >= 1000")
    gate = cfg["gate"]
    if gate["max_retries"] < 1 or not 1 <= gate["timeout"] <= 540:
        raise ValueError("gate.max_retries 须 >= 1 且 gate.timeout 须在 1–540 秒之间")
    if any(not isinstance(c, list) or not c or not all(isinstance(x, str) and x.strip() for x in c)
           for c in gate["commands"]):
        raise ValueError("gate.commands 每项必须是非空字符串数组")
    for lst in (cfg["scan"]["exclude"], cfg["protection"]["additional_paths"]):
        if not all(isinstance(x, str) for x in lst):
            raise ValueError("路径列表必须全为字符串")
        compile_globs(lst)
    return cfg


def load_config(arch_dir: Path, override: Path | None = None) -> dict:
    path = override or (arch_dir / "config.toml")
    if not path.exists():
        if override is not None:
            raise ValueError(f"找不到配置文件：{path}")
        return copy.deepcopy(DEFAULT_CONFIG)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return parse_config(text, str(path))


# ---------------------------------------------------------------- Rust classification & parsing
RS_USE = re.compile(r"\buse\s+([^;]+);")
RS_PATH = re.compile(r"\b((?:crate|super|self|[a-z_][a-z0-9_]*)(?:::[A-Za-z_]\w*)+)")
CFG_TEST = re.compile(r"#\s*\[\s*cfg\s*\(\s*test\s*\)\s*\]\s*(?:pub\s+)?mod\s+\w+\s*\{")
ALLOW_ATTR = re.compile(r"#!?\s*\[\s*allow\s*\(")


def crate_root(rel: str) -> str | None:
    parts = rel.split("/")
    if len(parts) >= 2 and parts[0] in ("apps", "crates", "modules"):
        return f"{parts[0]}/{parts[1]}"
    return None


def classify(rel: str) -> tuple[str, str | None] | None:
    parts = rel.split("/")
    head = parts[0]
    if head == "apps" or rel in ("src/main.rs",) or rel.startswith("src/bin/"):
        return "apps", None
    if head == "crates" and len(parts) >= 2:
        sub = parts[1]
        if sub in ("protocol", "kernel", "platform"):
            return sub, None
        return "platform", None
    if head == "modules" and len(parts) >= 2:
        mod = f"modules/{parts[1]}"
        if len(parts) == 2 or (len(parts) == 3 and parts[2] == "src"):
            return "facade", mod
        tail = parts[3:] if len(parts) >= 3 and parts[2] == "src" else parts[2:]
        if not tail or (len(tail) == 1 and tail[0] in ("lib.rs", "mod.rs")):
            return "facade", mod
        first = tail[0].removesuffix(".rs")
        if first in LAYERS:
            return first, mod
        return "module", mod
    return None


def is_test_file(rel: str) -> bool:
    parts = rel.split("/")
    return "tests" in parts or parts[-1] == "tests.rs" or parts[-1].endswith("_test.rs")


def validate_layout(rel: str) -> None:
    parts = rel.split("/")
    if parts[0] == "modules" and len(parts) >= 4 and parts[2] == "src":
        tail = [p.removesuffix(".rs") for p in parts[3:]]
        if sum(p in LAYERS for p in tail) > 1:
            raise ValueError(f"{rel} 禁止在模块内嵌套层目录")


MASK_RE = re.compile(r'//[^\n]*|/\*.*?\*/|r(#*)".*?"\1|"(?:\\.|[^"\\])*"', re.S)


def strip_comments_and_cfg_test(text: str) -> str:
    # Mask comments and string literals while preserving line numbers.
    text = MASK_RE.sub(lambda m: "\n" * m.group().count("\n") + " ", text)
    # Mask inline #[cfg(test)] mod ... { ... } blocks so unit tests don't trigger prod rules.
    out, pos = [], 0
    for m in CFG_TEST.finditer(text):
        if m.start() < pos:
            continue
        out.append(text[pos:m.start()])
        depth, i = 1, m.end()
        while i < len(text) and depth:
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
            i += 1
        out.append("\n" * text[m.start():i].count("\n"))
        pos = i
    out.append(text[pos:])
    return "".join(out)


def _expand_use(tree: str) -> list[str]:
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
        res.append(prefix.removesuffix("::")) if p == "self" else res.extend(prefix + q for q in _expand_use(p))
    return res


def extract_imports(clean: str) -> list[tuple[int, str]]:
    starts = [0] + [m.end() for m in re.finditer("\n", clean)]
    line_of = lambda idx: bisect.bisect_right(starts, idx)
    out, spans = [], []
    for m in RS_USE.finditer(clean):
        spans.append((m.start(), m.end()))
        out += [(line_of(m.start()), p) for p in _expand_use(m.group(1))]
    for m in RS_PATH.finditer(clean):
        if not any(a <= m.start() < b for a, b in spans):
            out.append((line_of(m.start()), m.group(1)))
    return out


class Resolver:
    def __init__(self, root: Path, all_files: list[Path]):
        self.root = root
        self.crates: dict[str, Path] = {}
        self.rs_paths: set[str] = set()
        self._crate_src_cache: dict[Path, Path | None] = {}
        for f in all_files:
            if f.name == "Cargo.toml":
                try:
                    m = tomllib.loads(f.read_text(encoding="utf-8-sig"))
                    name = m.get("lib", {}).get("name") or m.get("package", {}).get("name")
                except (tomllib.TOMLDecodeError, OSError):
                    continue
                if name:
                    self.crates[name.replace("-", "_")] = f.parent / "src"
            elif f.suffix == ".rs":
                self.rs_paths.add(f.with_suffix("").as_posix())
                p = f.parent
                while p != root and p.as_posix() not in self.rs_paths:
                    self.rs_paths.add(p.as_posix())
                    p = p.parent

    def rel(self, p: Path) -> str | None:
        try:
            r = os.path.relpath(os.path.normpath(str(p)), self.root).replace(os.sep, "/")
        except ValueError:
            return None
        return None if r.startswith("..") else ("" if r == "." else r)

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

    def _longest(self, base: Path, parts: list[str]) -> str | None:
        for i in range(len(parts), 0, -1):
            p = base.joinpath(*parts[:i])
            if p.as_posix() in self.rs_paths:
                return self.rel(p)
        return None

    def resolve(self, raw: str, file: Path) -> str | None:
        parts = raw.split("::")
        head = parts[0]
        if head == "crate":
            src = self._crate_src(file)
            return self._longest(src, parts[1:]) if src else None
        if head in ("self", "super"):
            d = file.parent if file.name in ("mod.rs", "lib.rs", "main.rs") else file.parent / file.stem
            while parts and parts[0] == "super":
                d, parts = d.parent, parts[1:]
            if parts and parts[0] == "self":
                parts = parts[1:]
            return self._longest(d, parts)
        if head in self.crates:
            base = self.crates[head]
            return self._longest(base, parts[1:]) or self.rel(base)
        src = self._crate_src(file)
        return self._longest(src, parts) if src else None


# ---------------------------------------------------------------- checker
class Checker:
    def __init__(self, root: Path, cfg: dict):
        self.root = root
        self.cfg = cfg
        self.excludes = compile_globs(cfg["scan"]["exclude"])
        self.levels = {code: cfg["rules"][key] for code, key in RULE_KEYS.items()}

    def walk(self) -> list[Path]:
        files = []
        for d, dirs, fs in os.walk(self.root):
            dirs[:] = [x for x in dirs if x not in EXCLUDE_DIRS]
            files += [Path(d) / f for f in fs]
        return files

    def run(self, changed: set[str] | None, explain: str | None, design: uml.Design | None) -> list[Finding]:
        all_files = self.walk()
        if design and changed and any(p.endswith((".mmd", "Cargo.toml")) for p in changed):
            changed = None
        resolver = Resolver(self.root, all_files)
        findings: list[Finding] = []
        edges: dict[str, dict[str, tuple[str, int]]] = {}
        layered: set[str] = set()
        seen_modules: set[str] = set()

        for f in all_files:
            if f.suffix == ".rs":
                rel = resolver.rel(f)
                if rel and not is_test_file(rel) and not matches_any(self.excludes, rel):
                    layer, mod = classify(rel) or (None, None)
                    if mod:
                        seen_modules.add(mod)
                        if layer in LAYERS:
                            layered.add(mod)

        if explain and not (self.root / explain).is_file():
            layer, mod = classify(explain) or ("未归类", None)
            print(f"{explain}: 层={layer} 模块={mod or '-'} 测试文件={is_test_file(explain)}")

        for f in all_files:
            if f.suffix != ".rs":
                continue
            rel = resolver.rel(f)
            if rel is None or matches_any(self.excludes, rel):
                continue
            if changed is not None and rel not in changed:
                continue
            if explain and rel != explain.replace("\\", "/"):
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
            findings += self._check_file(f, rel, text, resolver, edges, layered, explain is not None, design)

        if design:
            for mod in sorted(seen_modules - design.business_modules):
                findings.append(Finding("Diagram.Component", mod, 1, f"业务模块 {mod} 未在 {uml.DIAGRAM} 中声明"))
        elif self.cfg["uml"]["required"] and seen_modules and not explain:
            findings.append(Finding("Diagram.Component", sorted(seen_modules)[0], 1,
                                    f"已启用架构图，请先创建 {uml.DIAGRAM}"))

        if changed is None and explain is None:
            findings += _check_cycles(edges)

        for x in findings:
            x.level = self.levels.get(x.rule, "error")
        return [x for x in findings if x.level != "off"]

    def _check_file(self, f: Path, rel: str, text: str, resolver: Resolver,
                    edges: dict, layered: set[str], explain: bool, design: uml.Design | None) -> list[Finding]:
        out: list[Finding] = []
        test = is_test_file(rel)
        clean = strip_comments_and_cfg_test(text)
        if not test:
            max_lines = self.cfg["limits"]["file_lines"]
            non_empty = sum(1 for x in text.splitlines() if x.strip())
            if non_empty > max_lines:
                out.append(Finding("Size.FileLines", rel, 1, f"{non_empty} 非空行 > 上限 {max_lines}"))
            for i, line in enumerate(clean.splitlines(), 1):
                if ALLOW_ATTR.search(line):
                    out.append(Finding("Lint.NoSuppression", rel, i, f"禁止跳过检查：{line.strip()[:60]}"))
            try:
                validate_layout(rel)
            except ValueError as exc:
                out.append(Finding("Layout.NoNestedLayer", rel, 1, str(exc)))
                return out

        src = classify(rel)
        if explain:
            layer, mod = src or ("未归类", None)
            print(f"{rel}: 层={layer} 模块={mod or '-'} 测试文件={test}")
        if src is None:
            return out
        s_layer, s_mod = src
        s_crate = crate_root(rel)

        for n, raw in extract_imports(clean):
            if not test:
                for prefix in FORBID_IMPORTS.get(s_layer, ()):
                    if raw == prefix or raw.startswith(prefix + "::"):
                        out.append(Finding("Depend.ForbiddenImport", rel, n, f"{s_layer} 层禁止使用 `{raw}`"))
            tgt_rel = resolver.resolve(raw, f)
            tgt = classify(tgt_rel) if tgt_rel else None
            if explain:
                print(f"  L{n}: {raw} → {tgt_rel or '外部'} → {tgt[0] if tgt else '-'}")
            if tgt is None or test:
                continue
            t_layer, t_mod = tgt
            t_crate = crate_root(tgt_rel) if tgt_rel else None
            if design and s_crate and t_crate and s_crate != t_crate:
                both_business = bool(s_mod and t_mod)
                both_declared = s_crate in design.by_path and t_crate in design.by_path
                if (both_business or both_declared) and not design.allows(s_crate, t_crate):
                    out.append(Finding(
                        "Diagram.Component", rel, n,
                        f"未在 {uml.DIAGRAM} 中声明依赖 {design.describe(s_crate)} → {design.describe(t_crate)}",
                    ))
            if s_mod and t_mod and s_mod != t_mod:
                edges.setdefault(s_mod, {}).setdefault(t_mod, (rel, n))
                flat = s_mod not in layered and s_layer in ("module", "facade")
                if not (t_layer == "facade" and (s_layer in ("infra", "api", "facade") or flat)):
                    out.append(Finding("Depend.CrossModule", rel, n, f"{s_mod}/{s_layer} 不得访问 {t_mod}/{t_layer}"))
                continue
            if t_layer == s_layer:
                continue
            allowed = ALLOW.get(s_layer, [])
            if "*" not in allowed and t_layer not in allowed:
                out.append(Finding("Depend.Layer", rel, n, f"{s_layer} → {t_layer} 不允许（`{raw}`）"))
        return out


def _check_cycles(edges: dict[str, dict[str, tuple[str, int]]]) -> list[Finding]:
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
        out.append(Finding("Depend.Cycle", path, line, "模块循环：" + " ↔ ".join(comp)))
    return out


def git_changed(root: Path, base: str) -> set[str] | None:
    try:
        diff = subprocess.check_output(
            ["git", "diff", "--no-renames", "--name-only", "-z", "--relative", base, "--", "."], cwd=root)
        new = subprocess.check_output(
            ["git", "ls-files", "--others", "--exclude-standard", "-z"], cwd=root)
    except (OSError, subprocess.CalledProcessError):
        return None
    return {os.fsdecode(x) for x in (diff + new).split(b"\0") if x}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Arch-Guard（Rust Workspace 架构守卫）")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--config", type=Path, help="替代 .arch/config.toml 的配置文件")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--changed", metavar="BASE", help="增量检查相对 BASE 变更的 .rs 文件")
    mode.add_argument("--explain", metavar="FILE", help="查看文件的层归属与导入解析")
    mode.add_argument("--design", action="store_true", help="校验 architecture/components.mmd 与 architecture/spec-map.toml")
    mode.add_argument("--review-brief", action="store_true", help="按改动或 --crate 抽取精准设计切片与审查简报")
    ap.add_argument("--crate", action="append", default=[], help="配合 --review-brief 指定 crate（如 modules/order），可重复")
    a = ap.parse_args(argv)
    root = a.root.resolve()
    try:
        cfg = load_config(root / ".arch", a.config)
    except ValueError as exc:
        print(f"arch_check: 配置错误 {exc}", file=sys.stderr)
        return 2
    if a.review_brief:
        try:
            changed_set = git_changed(root, "HEAD") if not a.crate else None
            changed_rs = sorted(p for p in (changed_set or ()) if p.endswith((".rs", "Cargo.toml")))
            crates = a.crate or sorted({c for p in changed_rs if (c := crate_root(p))})
            if not crates and not a.crate:
                crates = sorted({c for f in Checker(root, cfg).walk() if f.suffix == ".rs"
                                 if (rel := f.relative_to(root).as_posix()) and (c := crate_root(rel))})
            res = spec_brief.build_brief(root, crates, changed_rs, max_chars=cfg["review"]["max_chars"])
            if not res:
                print(f"未命中任何规范切片（请核对 {spec_brief.SPEC_MAP} 或使用 --crate 指定目标）。")
                return 0
            print(res[0])
            return 0
        except (OSError, ValueError) as exc:
            print(f"error[SpecMap] {exc}")
            return 1
    try:
        design = None if a.explain else uml.load_design(root, require_file=a.design and not spec_brief.map_path(root))
        if a.design:
            slices_n = spec_brief.validate_map(root)
            msg = []
            if design:
                msg.append("Mermaid 包/部件图校验通过")
            if slices_n:
                msg.append(f"spec-map.toml {slices_n} 条切片锚点解析通过")
            print("；".join(msg) + " ✓")
            return 0
    except (OSError, ValueError) as exc:
        print(f"error[Diagram.Component] {exc}")
        return 1
    changed = git_changed(root, a.changed) if a.changed else None
    if a.changed and changed is None:
        print("arch_check: git 不可用，改为全量检查", file=sys.stderr)
    findings = Checker(root, cfg).run(changed, a.explain, design)
    if a.explain:
        for x in findings:
            print(x)
        return 0
    for x in sorted(findings, key=lambda x: (x.path, x.line, x.rule)):
        print(x)
    errors = sum(x.level == "error" for x in findings)
    warns = sum(x.level == "warn" for x in findings)
    print(f"\narch_check: {errors} 个错误，{warns} 个警告" if errors or warns else "arch_check: 通过 ✓")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
