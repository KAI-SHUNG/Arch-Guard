"""Logical package/component Mermaid parser, validator and local design lock.

Checks architecture/components.mmd (Mermaid flowchart subset):
- `subgraph ID["逻辑层名"] ... end` groups flat physical crates into logical layers/subsystems
- `CompID["modules/xxx"]` binds a component to a physical crate directory
- `A --> B` / `A -->|说明| B` / `A -.-> B` declares allowed dependencies, acyclic at both levels
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

DIAGRAM = "architecture/components.mmd"
LOCK = ".arch/.state/design"
EDITING = "editing"

ID = r"[A-Za-z_]\w*"
HEADER_RE = re.compile(r"^(?:flowchart|graph)\s+(?:TD|TB|LR|RL|BT)$")
SUBGRAPH_RE = re.compile(rf'^subgraph\s+({ID})(?:\s*\[\s*"?([^"\]]+)"?\s*\])?$')
NODE_RE = re.compile(rf'^({ID})\s*(?:\[\s*"?([^"\]]+)"?\s*\]|\(\s*"?([^")]+)"?\s*\))$')
ARROW_RE = re.compile(
    rf"^({ID})\s*(?:(?:-->|-\.->|==>)(?:\s*\|[^|]+\|)?|--\s*[^->]+\s*-->|-\.\s*[^->.]+\s*\.->)\s*({ID})$"
)


def _clean_path(path: str) -> str:
    path = path.strip().rstrip("/")
    if (not path or path.startswith("/") or "\\" in path or ":" in path
            or any(part in ("", ".", "..") for part in path.split("/"))):
        raise ValueError(f"需要项目相对路径：{path!r}")
    return path


def _read_lines(file: Path):
    raw = file.read_text(encoding="utf-8-sig").splitlines()
    items = []
    for n, line in enumerate(raw, 1):
        s = line.strip()
        if not s or s.startswith("%%"):
            continue
        if s.startswith("```"):
            raise ValueError(f"{DIAGRAM}:{n} 请直接写 Mermaid 内容，不要包含 Markdown 代码围栏")
        items.append((n, s))
    if not items or not HEADER_RE.match(items[0][1]):
        raise ValueError(f"{DIAGRAM} 首行需要 Mermaid 图声明，例如 flowchart TD 或 flowchart LR")
    yield from items[1:]


class Design:
    def __init__(self, file: Path):
        self.components: dict[str, str] = {}   # CompID -> physical crate path
        self.packages: dict[str, str] = {}     # PkgID -> logical layer/package label
        self.parent: dict[str, str] = {}       # CompID -> PkgID
        self.by_path: dict[str, str] = {}      # physical crate path -> CompID
        self.dependencies: set[tuple[str, str]] = set()
        self._parse(file)

    def _parse(self, file: Path) -> None:
        seen: set[str] = set()
        links: list[tuple[str, str, int]] = []
        pkg: str | None = None

        def reg(ident: str, line: int) -> None:
            if ident in seen:
                raise ValueError(f"{DIAGRAM}:{line} 重复标识 {ident}")
            seen.add(ident)

        for n, line in _read_lines(file):
            if line == "end":
                if not pkg:
                    raise ValueError(f"{DIAGRAM}:{n} 多余的 end")
                pkg = None
            elif line.startswith("subgraph "):
                m = SUBGRAPH_RE.match(line)
                if not m:
                    raise ValueError(f'{DIAGRAM}:{n} subgraph 需带英文标识，例如 subgraph OrderLayer["订单编排层"]')
                if pkg:
                    raise ValueError(f"{DIAGRAM}:{n} 禁止 subgraph 嵌套")
                reg(m[1], n)
                pkg = m[1]
                self.packages[pkg] = (m[2] or m[1]).strip()
            elif m := ARROW_RE.match(line):
                links.append((m[1], m[2], n))
            elif m := NODE_RE.match(line):
                reg(m[1], n)
                path = _clean_path(m[2] or m[3])
                if path in self.by_path:
                    raise ValueError(f"{DIAGRAM}:{n} 组件路径重复：{path}")
                self.components[m[1]] = path
                self.by_path[path] = m[1]
                if pkg:
                    self.parent[m[1]] = pkg
            else:
                raise ValueError(f"{DIAGRAM}:{n} 不支持的 Mermaid 语句：{line}")

        if pkg:
            raise ValueError(f"{DIAGRAM} subgraph {pkg} 缺少 end")
        if not self.components:
            raise ValueError(f"{DIAGRAM} 至少需要声明一个组件节点")
        if empty := self.packages.keys() - set(self.parent.values()):
            raise ValueError(f"{DIAGRAM} 空包缺少组件：{sorted(empty)}")

        raw_graph = TopologicalSorter()
        pkg_graph = TopologicalSorter()
        for src, dst, n in links:
            if src not in seen or dst not in seen:
                raise ValueError(f"{DIAGRAM}:{n} 引用了未声明的标识：{src} → {dst}")
            if src == dst:
                raise ValueError(f"{DIAGRAM}:{n} 禁止自依赖：{src}")
            if self.parent.get(src) == dst or self.parent.get(dst) == src:
                raise ValueError(f"{DIAGRAM}:{n} 组件不能与所属包建立依赖：{src} → {dst}")
            raw_graph.add(src, dst)
            self.dependencies.add((src, dst))
            ps, pd = self.parent.get(src, src), self.parent.get(dst, dst)
            if ps != pd:
                pkg_graph.add(ps, pd)
        try:
            raw_graph.prepare()
        except CycleError as exc:
            raise ValueError("组件依赖环：" + " → ".join(exc.args[1])) from exc
        try:
            pkg_graph.prepare()
        except CycleError as exc:
            names = [self.packages.get(x, x) for x in exc.args[1]]
            raise ValueError("包级依赖环：" + " → ".join(names)) from exc

    @property
    def business_modules(self) -> set[str]:
        return {p for p in self.components.values() if p.startswith("modules/")}

    def describe(self, path: str) -> str:
        comp = self.by_path.get(path)
        pkg = self.parent.get(comp) if comp else None
        return f"{path}({self.packages[pkg]})" if pkg else path

    def allows(self, src_path: str, dst_path: str) -> bool:
        if src_path == dst_path:
            return True
        src = self.by_path.get(src_path)
        dst = self.by_path.get(dst_path)
        if not src or not dst:
            return False
        if (src, dst) in self.dependencies:
            return True
        ps, pd = self.parent.get(src), self.parent.get(dst)
        if ps and (ps, dst) in self.dependencies:
            return True
        if pd and (src, pd) in self.dependencies:
            return True
        return bool(ps and pd and ps != pd and (ps, pd) in self.dependencies)


def diagram_path(root: Path) -> Path | None:
    path = root / DIAGRAM
    if not path.is_file():
        return None
    if path.resolve() != path:
        raise ValueError(f"{DIAGRAM} 不能使用符号链接")
    return path


def digest(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()


def baseline(root: Path, file: Path | None) -> str:
    lock = root / LOCK
    if lock.exists():
        return json.loads(lock.read_text(encoding="ascii"))
    if not (root / ".git").exists():
        return ""
    try:
        tracked = subprocess.check_output(
            ["git", "ls-tree", "--name-only", "HEAD", "--", DIAGRAM],
            cwd=root, stderr=subprocess.DEVNULL, timeout=5,
        ).strip()
        if not tracked:
            return ""
        if not file:
            return "deleted"
        diff = subprocess.check_output(
            ["git", "diff", "--name-only", "HEAD", "--", DIAGRAM],
            cwd=root, stderr=subprocess.DEVNULL, timeout=5,
        ).strip()
        return "modified" if diff else digest(file)
    except (OSError, subprocess.SubprocessError):
        return ""


def write_lock(root: Path, value: str) -> None:
    path = root / LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="ascii")


def edit_guard(root: Path, rel: str, required: bool, is_business: bool) -> str:
    is_diagram = rel == DIAGRAM
    if not is_diagram and not is_business:
        return ""
    file = diagram_path(root)
    locked = baseline(root, file)
    if is_diagram:
        if locked and locked != EDITING:
            return f"{DIAGRAM} 已锁定。取得维护者确认后，先运行 python .arch/arch_check.py --revise-design。"
        return ""
    if file or locked or required:
        if not file or locked != digest(file):
            return f"请先维护 {DIAGRAM}，校验通过后运行 python .arch/arch_check.py --lock-design。"
    return ""


def prepare(root: Path, args, required: bool) -> Design | None:
    if args.revise_design:
        write_lock(root, EDITING)
        print(f"设计已解锁，可编辑 {DIAGRAM}；完成后请重新 --lock-design。")
        return None
    file = diagram_path(root)
    locked = baseline(root, file)
    if not file and not (locked or args.design or args.lock_design):
        return None
    if not file:
        raise ValueError(f"缺少 {DIAGRAM}，请先创建 Mermaid 包/部件图（见 .arch/UML.md）")
    current = digest(file)
    if locked and locked not in (EDITING, current) and not args.design:
        raise ValueError(f"已锁定的 {DIAGRAM} 被修改。请恢复，或确认后执行 --revise-design 再 --lock-design。")
    design = Design(file)
    if args.lock_design:
        write_lock(root, current)
        print("Mermaid 包/部件图已锁定")
    elif args.design:
        print("Mermaid 包/部件图校验通过")
    elif locked == EDITING:
        raise ValueError(f"{DIAGRAM} 尚在编辑中，实施前请运行 --lock-design")
    return design
