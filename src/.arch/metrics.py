"""Optional S1 measurements. Python AST and conservative brace-based estimates."""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass

BLOCKS = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try,
          ast.TryStar, ast.Match)
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def python_depth(body):
    depth = 0
    for node in body:
        if isinstance(node, BLOCKS):
            branches = [node.body] if hasattr(node, "body") else []
            branches.extend(item.body for item in getattr(node, "cases", []))
            branches.extend(item.body for item in getattr(node, "handlers", []))
            branches.extend([getattr(node, "orelse", []), getattr(node, "finalbody", [])])
            depth = max(depth, 1 + max(python_depth(branch) for branch in branches))
    return depth


def python_metrics(text):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return  # Incomplete edits are handled by the project's compiler or linter.
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            methods = {f.name for f in node.body if isinstance(f, FUNCTIONS) and not f.name.startswith("_")}
            yield node.lineno, "public_methods", len(methods)
        if isinstance(node, FUNCTIONS):
            args = node.args
            positional = args.posonlyargs + args.args
            count = len(positional) + len(args.kwonlyargs) + bool(args.vararg) + bool(args.kwarg)
            if positional and positional[0].arg in ("self", "cls"):
                count -= 1
            yield node.lineno, "parameters", count
            yield node.lineno, "function_lines", node.end_lineno - node.lineno + 1
            yield node.lineno, "nesting", python_depth(node.body)


# Keep offsets stable while masking common strings and comments.
LITERALS = re.compile(r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`""", re.S)
CONTROL = re.compile(r"\b(?:if|for|while|switch|catch|match|loop|try|else|do)\b")
TYPE = re.compile(r"\b(class|struct|impl)(?:<[^>]*>)?\s+([\w:]+)")
RECEIVER = re.compile(r"\bfunc\s*\(\s*(?:\w+\s+)?\*?(\w+)[^)]*\)\s*(\w+)")
ACCESS = re.compile(r"\b(public|protected|private)\s*:")


def parameter_count(params):
    depth = 0
    parts = []
    start = 0
    for index, char in enumerate(params):
        if char in "([{<":
            depth += 1
        elif char in ")]}>":
            depth = max(depth - 1, 0)
        elif char == "," and not depth:
            parts.append(params[start:index].strip())
            start = index + 1
    parts.append(params[start:].strip())
    return sum(bool(p) and p != "void" and not re.fullmatch(r"&?\s*(?:mut\s+)?self", p)
               for p in parts)


@dataclass
class Function:
    line: int
    max_depth: int = 0
    depth: int = 0


def parameters(header, lang):
    if lang in ("rs", "go") and not re.search(r"\b(?:fn|func)\b", header):
        return None
    if CONTROL.search(header) or "(" not in header or ")" not in header:
        return None
    signature = RECEIVER.sub(r"func \2", header)
    return signature.split("(", 1)[1].rsplit(")", 1)[0]


@dataclass
class Block:
    kind: str = "other"
    owner: str = ""
    public: bool = False

    def access(self, header):
        if access := ACCESS.search(header):
            self.public = access[1] == "public"


def record_method(owners, parent, header, lang, line):
    if lang == "go" and (recv := RECEIVER.search(header)):
        if recv[2][0].isupper():
            owners.setdefault(recv[1], [line, 0])[1] += 1
    elif parent.owner:
        parent.access(header)
        public = parent.public
        if lang == "rs":
            public = bool(re.search(r"\bpub\s+", header))
        elif lang == "ts":
            public = not re.search(r"\b(?:private|protected)\b|#\w+", header)
        if public:
            owners[parent.owner][1] += 1


def fragments(text):
    text = LITERALS.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), text)
    last, line = 0, 1
    for token in re.finditer(r"[{};]", text):
        fragment = text[last:token.start()]
        last = token.end()
        line += fragment.count("\n")
        yield token[0], fragment.strip(), line - fragment.lstrip().count("\n"), line


def brace_metrics(text, lang):
    stack = [Block()]
    owners = {}
    active = None
    for token, header, first, line in fragments(text):
        if token == ";":
            stack[-1].access(header)
            continue
        if token == "}":
            if len(stack) == 1:
                continue
            kind = stack.pop().kind
            if kind == "function":
                yield active.line, "function_lines", line - active.line + 1
                yield active.line, "nesting", active.max_depth
                active = None
            elif kind == "control":
                active.depth -= 1
            continue
        block = Block()
        if active:
            if CONTROL.search(header):
                active.depth += 1
                active.max_depth = max(active.depth, active.max_depth)
                block.kind = "control"
        elif (params := parameters(header, lang)) is not None:
            active = Function(first)
            block.kind = "function"
            yield first, "parameters", parameter_count(params)
            record_method(owners, stack[-1], header, lang, first)
        elif declaration := TYPE.search(header):
            block = Block("type", declaration[2], declaration[1] != "class")
            owners.setdefault(block.owner, [first, 0])
        stack.append(block)
    for start, count in owners.values():
        yield start, "public_methods", count


def exceeded(text, lang, limits):
    # -1 disables a metric. Keep accepting 0 from earlier project configurations.
    if not any(limits[key] > 0 for key in ("parameters", "function_lines", "nesting", "public_methods")):
        return
    measurements = python_metrics(text) if lang == "py" else brace_metrics(text, lang)
    for line, key, count in measurements:
        if 0 < limits[key] < count:
            yield line, f"{key} = {count} > {limits[key]}"
