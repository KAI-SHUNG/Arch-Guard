"""Targeted Markdown spec slicing (architecture/spec-map.toml) for coding & subagent review.

Maps Rust workspace crates (modules/*, crates/*, apps/*) to Markdown sections by
`file#Heading` (dynamically resolved to exact line numbers) or `file:start-end`.
"""
from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

SPEC_MAP = "architecture/spec-map.toml"
TASK_FILE = ".arch/.state/task.md"
BRIEF_FILE = ".arch/.state/review-brief.md"

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
LINE_RANGE_RE = re.compile(r"^([^#:]+):(\d+)-(\d+)$")
REQ_ID_RE = re.compile(r"\b[A-Z]{2,6}-\d+\b")

RUBRIC = """请以独立只读视角对照上方「本轮任务范围 + 精准设计切片 + git diff + 测试结果」逐项核查（禁止采信主 Agent 的完成总结；每一项结论必须给出 `文件:行号` 证据；未在本轮范围内的后续规划项不判失败）：
1. **数据与表边界**：`infra/` 与迁移 SQL 是否只访问本模块表归属，无跨模块 JOIN 或越权写表？
2. **核心不变量与安全红线**：是否遵守本模块核心不变量、安全隔离边界，无凭据/令牌泄露？
3. **异常与拒绝分支**：本轮范围内的拒绝、异常、歧义路径是否同时有真实实现与测试断言？
4. **三套模型与错误翻译**：DTO / Entity / Row 是否分离，驱动或外部错误是否在边界正确翻译？
5. **测试真实性**：有无 `todo!()`、空壳测试、放水断言或用 Mock 掩盖真实逻辑？
结论格式：`PASS` / `FAIL` / `UNVERIFIED` + 逐项 `文件:行号` 依据。"""


@dataclass
class Slice:
    selector: str
    path: str
    start: int
    end: int
    heading: str
    text: str


def _clean_rel(path: str) -> str:
    path = path.strip().replace("\\", "/").rstrip("/")
    if not path or path.startswith("/") or ":" in path or any(p in ("", ".", "..") for p in path.split("/")):
        raise ValueError(f"spec-map 需要项目相对路径：{path!r}")
    return path


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("`", "").strip()).lower()


def _parse_headings(lines: list[str]) -> list[tuple[int, int, str]]:
    """Return [(line_no_1based, level, raw_title)] ignoring fenced code blocks."""
    out, fence = [], None
    for idx, line in enumerate(lines, 1):
        s = line.lstrip()
        if fence:
            if s.startswith(fence):
                fence = None
            continue
        if s.startswith(("```", "~~~")):
            fence = s[:3]
            continue
        if m := HEADING_RE.match(line):
            out.append((idx, len(m[1]), m[2].strip()))
    return out


def resolve_selector(root: Path, selector: str) -> Slice:
    if "#" in selector:
        raw_path, query = selector.split("#", 1)
        rel = _clean_rel(raw_path)
        file = root / rel
        if not file.is_file():
            raise ValueError(f"{SPEC_MAP}: 找不到文档 {rel}")
        lines = file.read_text(encoding="utf-8-sig").splitlines()
        headings = _parse_headings(lines)
        q = _norm(query)
        if not q:
            raise ValueError(f"{SPEC_MAP}: 标题选择器为空：{selector!r}")
        match_i = None
        for matcher in (
            lambda title: _norm(title) == q,
            lambda title: _norm(title).startswith(q),
            lambda title: q in _norm(title),
        ):
            match_i = next((i for i, (_, _, t) in enumerate(headings) if matcher(t)), None)
            if match_i is not None:
                break
        if match_i is None:
            raise ValueError(f"{SPEC_MAP}: 在 {rel} 中未找到标题 `{query}`")
        start, level, title = headings[match_i]
        end = len(lines)
        for next_line, next_level, _ in headings[match_i + 1:]:
            if next_level <= level:
                end = next_line - 1
                break
        while end > start and (not lines[end - 1].strip() or lines[end - 1].strip() == "---"):
            end -= 1
        return Slice(selector, rel, start, end, title, "\n".join(lines[start - 1:end]))

    if m := LINE_RANGE_RE.match(selector):
        rel = _clean_rel(m[1])
        start, end = int(m[2]), int(m[3])
        if start < 1 or end < start:
            raise ValueError(f"{SPEC_MAP}: 无效行区间 {selector!r}")
        file = root / rel
        if not file.is_file():
            raise ValueError(f"{SPEC_MAP}: 找不到文档 {rel}")
        lines = file.read_text(encoding="utf-8-sig").splitlines()
        if start > len(lines):
            raise ValueError(f"{SPEC_MAP}: {rel} 仅有 {len(lines)} 行，超出 {selector!r}")
        end = min(end, len(lines))
        return Slice(selector, rel, start, end, f"L{start}-L{end}", "\n".join(lines[start - 1:end]))

    rel = _clean_rel(selector)
    file = root / rel
    if not file.is_file():
        raise ValueError(f"{SPEC_MAP}: 找不到文档 {rel}")
    lines = file.read_text(encoding="utf-8-sig").splitlines()
    return Slice(selector, rel, 1, max(1, len(lines)), rel, "\n".join(lines))


def map_path(root: Path) -> Path | None:
    p = root / SPEC_MAP
    if not p.is_file():
        return None
    if p.resolve() != p:
        raise ValueError(f"{SPEC_MAP} 不能使用符号链接")
    return p


def load_map(root: Path) -> dict | None:
    file = map_path(root)
    if not file:
        return None
    try:
        raw = tomllib.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"{SPEC_MAP}: {exc}") from exc
    valid_top = {"global", "modules", "crates", "apps"}
    if unknown := set(raw) - valid_top:
        raise ValueError(f"{SPEC_MAP}: 未知顶层节 {sorted(unknown)}（仅支持 global / modules / crates / apps）")

    global_sections = raw.get("global", {}).get("sections", [])
    if not isinstance(global_sections, list) or not all(isinstance(s, str) and s.strip() for s in global_sections):
        raise ValueError(f"{SPEC_MAP}: [global].sections 应为非空字符串列表")

    entries: dict[str, list[str]] = {}
    for group in ("modules", "crates", "apps"):
        tbl = raw.get(group, {})
        if not isinstance(tbl, dict):
            raise ValueError(f"{SPEC_MAP}: [{group}] 应为表")
        for key, body in tbl.items():
            if not isinstance(body, dict) or set(body) - {"sections"}:
                raise ValueError(f"{SPEC_MAP}: [{group}.{key}] 仅支持 sections 字段")
            secs = body.get("sections", [])
            if not isinstance(secs, list) or not all(isinstance(s, str) and s.strip() for s in secs):
                raise ValueError(f"{SPEC_MAP}: [{group}.{key}].sections 应为字符串列表")
            crate = key if "/" in key else f"{group}/{key}"
            entries[_clean_rel(crate)] = secs
    return {"global": global_sections, "crates": entries}


def validate_map(root: Path) -> int:
    spec = load_map(root)
    if not spec:
        return 0
    count = 0
    for sel in [*spec["global"], *(s for secs in spec["crates"].values() for s in secs)]:
        resolve_selector(root, sel)
        count += 1
    return count


def collect_slices(root: Path, crates: list[str]) -> list[Slice]:
    spec = load_map(root)
    if not spec:
        return []
    selectors: list[str] = []
    matched_crate = False
    for crate in sorted(set(crates)):
        if crate in spec["crates"]:
            matched_crate = True
            selectors.extend(spec["crates"][crate])
    if not matched_crate and not spec["global"]:
        return []
    ordered: list[str] = []
    for sel in [*spec["global"], *selectors]:
        if sel not in ordered:
            ordered.append(sel)
    return [resolve_selector(root, sel) for sel in ordered]


def read_task_focus(root: Path, fallback_input: str = "") -> tuple[str, str]:
    """Return (source_label, text) from .arch/.state/task.md or fallback user prompt."""
    task = root / TASK_FILE
    if task.is_file():
        text = task.read_text(encoding="utf-8-sig").strip()
        if text:
            return TASK_FILE, text
    if fallback_input and fallback_input.strip():
        return "用户本轮指令", fallback_input.strip()
    return "未声明", "未提供本轮任务焦点文件（.arch/.state/task.md）；请以 git diff 改动范围为审查边界，勿因规划中未开工的后续需求判失败。"


def snapshot_digest(root: Path, changed_files: list[str]) -> str:
    h = hashlib.sha256()
    targets = set(changed_files)
    if map_path(root):
        targets.add(SPEC_MAP)
    if (root / TASK_FILE).is_file():
        targets.add(TASK_FILE)
    for rel in sorted(targets):
        p = root / rel
        h.update(rel.encode("utf-8") + b"\0")
        h.update(p.read_bytes() if p.is_file() else b"<deleted>")
        h.update(b"\0")
    return h.hexdigest()[:20]


def build_brief(
    root: Path,
    crates: list[str],
    changed_files: list[str],
    *,
    user_input: str = "",
    max_chars: int = 12000,
) -> tuple[str, list[Slice]] | None:
    slices = collect_slices(root, crates)
    if not slices:
        return None
    source_label, focus_text = read_task_focus(root, user_input)
    ids = sorted(set(REQ_ID_RE.findall(focus_text)))

    parts = [
        "# 独立只读审查简报（Arch-Guard）",
        "",
        f"## 1. 本轮任务范围（来源：{source_label}）",
        focus_text,
    ]
    if ids:
        parts.append(f"\n> 本轮显式提及的需求编号：{', '.join(ids)}（其余未提及编号视为后续迭代，不判漏实现）。")
    if changed_files:
        parts += ["", "## 2. 本轮实际改动文件（客观事实）", *(f"- `{f}`" for f in sorted(changed_files))]
    parts += ["", "## 3. 命中的精准设计规范切片（带精确行号）"]
    for sl in slices:
        parts.append(f"- `{sl.path}:L{sl.start}-L{sl.end}`（{sl.heading}）")

    budget = max(1000, max_chars)
    used = 0
    for sl in slices:
        header = f"\n### {sl.path}:L{sl.start}-L{sl.end} — {sl.heading}\n"
        body = sl.text
        if used + len(body) > budget:
            remain = max(0, budget - used)
            if remain < 200:
                parts.append(header + f"> （已达切片字符上限 {budget}，请直接读取 `{sl.path}` 第 {sl.start}–{sl.end} 行）")
                continue
            body = body[:remain] + f"\n...（已截断，完整内容见 `{sl.path}` 第 {sl.start}–{sl.end} 行）"
        parts.append(header + body)
        used += len(body)

    parts += ["", "## 4. 五项红线核查清单", RUBRIC]
    return "\n".join(parts) + "\n", slices
