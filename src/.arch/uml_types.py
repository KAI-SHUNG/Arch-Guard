"""Compare classified production types with the diagram. No imports of project code."""
import ast
import re
from dataclasses import dataclass, field

from uml import MEMBER


@dataclass
class Type:
    name: str
    kind: str
    line: int
    members: dict = field(default_factory=dict)
    bases: set = field(default_factory=set)
    implementations: dict = field(default_factory=dict)


def compact(value):
    return re.sub(r"\s+", "", value)


def parts(value):
    depth, start = 0, 0
    for i, ch in enumerate(value + ","):
        if ch in "<([{":
            depth += 1
        elif ch in ">)]}":
            depth = max(0, depth - 1)
        elif ch == "," and not depth:
            if item := value[start:i].strip():
                yield item
            start = i + 1


def signature(params, result):
    types = []
    for param in parts(params):
        if re.fullmatch(r"(?:&\s*(?:'\w+\s+)?)?(?:mut\s+)?self|void", param):
            continue
        types.append(re.sub(r"^(?:mut\s+)?\w+\s*:(?!:)\s*", "", param))
    return compact("(" + ",".join(types) + "):" + result)


def python_types(text, path):
    for node in ast.parse(text, path).body:
        if not isinstance(node, ast.ClassDef):
            continue
        bases = {ast.unparse(b).split("[")[0].split(".")[-1] for b in node.bases}
        kind = "interface" if bases & {"Protocol", "ABC"} else "enum" if "Enum" in bases else "class"
        cls = Type(node.name, kind, node.lineno, bases=bases)
        for item in node.body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                cls.members[item.target.id] = compact(ast.unparse(item.annotation))
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = item.args
                values = [*args.posonlyargs, *args.args]
                if values and values[0].arg in ("self", "cls"):
                    values.pop(0)
                values.extend(x for x in [args.vararg, *args.kwonlyargs, args.kwarg] if x)
                params = ",".join(ast.unparse(a.annotation) if a.annotation else "?" for a in values)
                result = ast.unparse(item.returns) if item.returns else "None"
                cls.members[item.name] = signature(params, result)
        yield cls


# Mask literals without treating Rust lifetimes as character literals.
MASK = re.compile(r"""//[^\n]*|/\*.*?\*/|r(\#*)".*?"\1|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\\n])'|\x60[^\x60]*\x60""", re.S)
RUST = re.compile(r"#\s*\[\s*cfg\s*\(\s*test\s*\)\s*\]\s*mod\s+\w+\s*\{|"
                  r"\b(struct|trait|enum)\s+(\w+)[^;{]*([;{])|"
                  r"\bimpl\s*(?:<[^{};]*?>\s*)?(?:(?:[\w:]+::)?(\w+)(?:<[^{};]*?>)?\s+for\s+)?"
                  r"(?:[\w:]+::)?(\w+)[^;{]*\{")
RUST_FN = re.compile(r"\b(?:(pub(?:\([^)]*\))?)\s+)?(?:async\s+|unsafe\s+|const\s+)*fn\s+"
                     r"(\w+)(?:<[^;{]*?>)?\s*\(([^;{]*?)\)\s*(?:->\s*([^;{]*?))?\s*(?:where\b[^;{]*)?[;{]")
OTHER = re.compile(r"\b(?:type\s+(\w+)\s+(struct|interface)|(class|interface|struct|enum)\s+(\w+))([^;{}]*)\{")


def body(text, start):
    """Keep direct declarations only. Skip nested blocks including method bodies."""
    depth, last, chunks = 1, start, []
    for token in re.compile(r"[{}]").finditer(text, start):
        if depth == 1:
            chunks.append(text[last:token.start()] + ("{" if token[0] == "{" else ""))
        depth += 1 if token[0] == "{" else -1
        if not depth:
            return "".join(chunks), token.end()
        if depth == 1:
            last = token.end()
    raise ValueError("未闭合的类型或实现块")


def rust_types(text):
    types, impls = {}, []
    end = 0
    for m in RUST.finditer(text):
        if m.start() < end:
            continue
        content, end = ("", m.end()) if m[3] == ";" else body(text, m.end())
        if m[0].startswith("#"):
            continue  # Skip the entire inline test module, preserving source line numbers.
        if m[5]:
            impls.append((m[5], m[4], content))
            continue
        kind = {"struct": "class", "trait": "interface", "enum": "enum"}[m[1]]
        cls = Type(m[2], kind, text.count("\n", 0, m.start()) + 1)
        if cls.name in types:
            raise ValueError(f"重复定义 {cls.name}")
        types[cls.name] = cls
        if kind == "interface":
            impls.append((cls.name, "", content))
        elif kind == "class":
            for part in parts(content):
                if field_match := re.search(r"\b(\w+)\s*:(?!:)\s*(.+)$", part, re.S):
                    cls.members[field_match[1]] = compact(field_match[2])
    for name, trait, content in impls:
        if name not in types:
            continue
        cls = types[name]
        target = cls.implementations.setdefault(trait, {}) if trait else cls.members
        for fn in RUST_FN.finditer(content):
            if trait is not None or fn[1]:
                target[fn[2]] = signature(fn[3], fn[4] or "()")
    return types.values()


def brace_types(text, lang):
    """Simple TS, Go and C++ declarations. Complex signatures require project tools."""
    for m in OTHER.finditer(text):
        name = m[1] or m[4]
        kind = m[2] or m[3]
        cls = Type(name, "class" if kind == "struct" else kind, text.count("\n", 0, m.start()) + 1)
        cls.bases.update(re.findall(r"\w+", m[5]))
        content, _ = body(text, m.end())
        if lang == "go":
            content += "".join("\n" + f[2] for f in re.finditer(
                r"\bfunc\s*\(([^)]*)\)\s*([^{]+)\{", text) if re.search(rf"\b{name}$", f[1]))
            for fn in re.finditer(r"(\w+)\s*\(([^)]*)\)[ \t]*([^\n;]*)", content):
                params = ",".join(p.split()[-1] for p in parts(fn[2]))
                cls.members[fn[1]] = signature(params, fn[3] or "void")
            for f in re.finditer(r"(?m)^\s*(\w+)\s+([^\n;()]+)$", content):
                cls.members[f[1]] = compact(f[2])
        elif lang == "ts":
            for f in re.finditer(r"(\w+)\s*(\([^)]*\))?\s*:\s*([^;{\n]+)", content):
                cls.members[f[1]] = signature(f[2][1:-1], f[3]) if f[2] else compact(f[3])
        else:
            for f in re.finditer(r"([\w:*&<>]+)\s+(\w+)\s*(\([^)]*\))?\s*(?:const\s*)?[;{=]", content):
                params = (re.sub(r"\s+\w+$", "", p) for p in parts((f[3] or "")[1:-1]))
                cls.members[f[2]] = signature(",".join(params), f[1]) if f[3] else compact(f[1])
        yield cls


def members(expected, actual):
    for name, line in expected.members.items():
        m = MEMBER.fullmatch(line)
        want = signature(m[3][1:-1], m[4]) if m[3] else compact(m[4])
        if actual.get(name) != want:
            yield f"预期 {line}，实际 {actual.get(name, '未找到')}"


class Inventory:
    def __init__(self, design):
        self.design = design
        self.modules = set()
        self.types = {}
        self.errors = []

    def edge(self, src, dst, rel, line):
        if self.design:
            pair = tuple(self.design.by_path.get(x, x) for x in (src, dst))
            if pair not in self.design.dependencies:
                self.errors.append((rel, line, f"未设计的组件依赖 {pair[0]} → {pair[1]}"))

    def add(self, module, rel, lang, text):
        if not self.design:
            raise ValueError(f"{rel} 编码前应先创建 architecture/components.puml 和相关 UML")
        if module not in self.design.by_path and module not in self.modules:
            self.errors.append((rel, 1, f"未设计的模块 {module}"))
        self.modules.add(module)
        try:
            if lang == "py":
                found = python_types(text, rel)
            else:
                masked = MASK.sub(lambda m: "\n" * m[0].count("\n") + " ", text)
                found = rust_types(masked) if lang == "rs" else brace_types(masked, lang)
            for cls in found:
                key = (rel, cls.name)
                if key in self.types:
                    raise ValueError(f"重复类型 {cls.name}")
                self.types[key] = cls
        except (SyntaxError, ValueError) as exc:
            self.errors.append((rel, 1, f"无法验证类型 {exc}"))

    def compare(self, changed):
        yield from self.errors
        if not self.design:
            return
        d = self.design
        if changed is None:
            for module in sorted(d.by_path.keys() - self.modules):
                yield module, 1, "设计中的组件没有已归类源码"
        for key, cls in d.classes.items():
            if changed is not None and cls.file not in changed:
                continue
            actual = self.types.pop((cls.file, cls.name), None)
            if not actual or (actual.kind != cls.kind and not (cls.kind == "interface" and cls.file.endswith((".hpp", ".h")))):
                yield cls.file, 1, f"缺少 {cls.kind} {cls.name} 或位置错误"
                continue
            for issue in members(cls, actual.members):
                yield cls.file, actual.line, f"{key} {issue}"
            if cls.file.endswith((".rs", ".py")):
                allowed = set(cls.members)
                for src, arrow, dst in d.relations:
                    if src == key and arrow == "..|>":
                        allowed.update(d.classes[dst].members)
                for method in sorted(actual.members.keys() - allowed):
                    if actual.members[method].startswith("(") and not method.startswith("_"):
                        yield cls.file, actual.line, f"{key} 未设计的公开方法 {method}"
            for src, arrow, dst in d.relations:
                if src != key or arrow != "..|>":
                    continue
                interface = d.classes[dst]
                if cls.file.endswith(".rs"):
                    methods = actual.implementations.get(interface.name)
                else:
                    explicit = interface.name in actual.bases or cls.file.endswith((".py", ".go"))
                    methods = actual.members if explicit else None
                if methods is None:
                    yield cls.file, actual.line, f"{key} 未实现 {dst}"
                else:
                    for issue in members(interface, methods):
                        yield cls.file, actual.line, f"{key} 实现 {dst} 时{issue}"
        for (path, name), cls in self.types.items():
            yield path, cls.line, f"未设计的类型 {name} 或位置错误"
