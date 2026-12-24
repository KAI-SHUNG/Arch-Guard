"""Read a deliberately small PlantUML subset. Never execute PlantUML or includes."""
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from pathlib import PurePosixPath
import re

ID = r"[A-Za-z_]\w*"
MEMBER = re.compile(r"([+-])(" + ID + r")(\(.*\))?\s*:\s*(.+)")


@dataclass
class Class:
    name: str
    kind: str
    file: str
    module: str
    members: dict = field(default_factory=dict)


def location(path):
    if (not path or path.startswith("/") or "\\" in path or ":" in path or
            any(part in ("", ".", "..") for part in path.split("/"))):
        raise ValueError(f"需要项目相对路径 {path}")
    return path


def lines(file):
    raw = file.read_text(encoding="utf-8-sig").strip().splitlines()
    if len(raw) < 2 or raw[0].strip() != "@startuml" or raw[-1].strip() != "@enduml":
        raise ValueError(f"{file} 需要 @startuml 和 @enduml")
    for n, line in enumerate(raw[1:-1], 2):
        line = line.strip()
        if line and (not line.startswith("'") or line.startswith("' @")):
            yield n, line


class Design:
    def __init__(self, checker, files):
        self.modules = {}     # logical ID -> classifier module path
        self.classes = {}
        self.actors = set()
        self.cases = set()
        self.dependencies = set()
        self.relations = []
        self.sequences = {}
        self.origins = {}
        links = []
        for file in files:
            rel = file.relative_to(checker.root).as_posix()
            kind = file.stem
            if file.parent.name == "sequences":
                if kind in self.sequences:
                    raise ValueError(f"{rel} 用例时序图重复 {kind}")
                self.sequences[kind] = (rel, list(lines(file)))
                continue
            if kind not in ("components", "classes", "usecases"):
                raise ValueError(f"无法识别的 UML 文件 {rel}")
            path, current = "", None
            for n, line in lines(file):
                where = f"{rel}:{n}"
                if current:
                    if line == "}":
                        current = None
                    elif m := MEMBER.fullmatch(line):
                        if m[2] in current.members:
                            raise ValueError(f"{where} 成员重复 {m[2]}")
                        current.members[m[2]] = line
                    else:
                        raise ValueError(f"{where} 成员格式应为 +name: Type 或 +method(a: T): R，收到 {line}")
                    continue
                if kind == "components" and (m := re.fullmatch(rf'component "([^"]+)" as ({ID})', line)):
                    self.register(m[2], rel)
                    if m[1] in self.modules.values():
                        raise ValueError(f"{where} 组件位置重复 {m[1]}")
                    self.modules[m[2]] = location(m[1])
                elif kind == "classes" and line.startswith("' @file "):
                    path = location(line[8:].strip())
                elif kind == "classes" and (m := re.fullmatch(
                        rf'(class|interface|enum) (?:"({ID})" as )?({ID})(\s*\{{)?', line)):
                    self.register(m[3], rel)
                    module = (checker.classify(path) or (None, None))[1]
                    if not module or not PurePosixPath(path).suffix:
                        raise ValueError(f"{where} 需要可归类的 ' @file 路径，收到 {path!r}")
                    cls = Class(m[2] or m[3], m[1], path, module)
                    self.classes[m[3]] = cls
                    if m[4]:
                        current = cls
                elif kind == "usecases" and (m := re.fullmatch(rf'(actor|usecase) (?:"[^"]+" as )?({ID})', line)):
                    self.register(m[2], rel)
                    (self.cases if m[1] == "usecase" else self.actors).add(m[2])
                elif m := re.fullmatch(rf"({ID})\s*(\.\.\|>|\.\.>|-->)\s*({ID})(?:\s*:.+)?", line):
                    links.append((kind, *m.groups(), where))
                else:
                    raise ValueError(f"{where} 不支持的 UML 语句 {line}")
            if current:
                raise ValueError(f"{rel} 类 {current.name} 缺少右花括号")
        self.validate(links)

    def register(self, key, rel):
        if key in self.origins:
            raise ValueError(f"{rel} 重复标识 {key}，也见 {self.origins[key]}")
        self.origins[key] = rel

    def validate(self, links):
        if not self.modules or not self.classes or not self.cases:
            raise ValueError("请补齐 architecture/components.puml、classes.puml、usecases.puml 和 sequences/<用例ID>.puml")
        self.by_path = {path: key for key, path in self.modules.items()}
        positions = set()
        for cls in self.classes.values():
            if cls.module not in self.by_path:
                raise ValueError(f"{cls.file} 的模块 {cls.module} 未在组件图中声明")
            if (cls.file, cls.name) in positions:
                raise ValueError(f"{cls.file} 重复的类 {cls.name}")
            positions.add((cls.file, cls.name))
        covered = set()
        graph = TopologicalSorter()
        for kind, a, arrow, b, where in links:
            if kind == "components" and a in self.modules and b in self.modules and arrow != "..|>":
                graph.add(a, b)
                self.dependencies.add((a, b))
            elif kind == "classes" and a in self.classes and b in self.classes:
                if arrow == "..|>" and self.classes[b].kind != "interface":
                    raise ValueError(f"{where} {b} 不是接口")
                self.relations.append((a, arrow, b))
            elif kind == "usecases" and a in self.actors and b in self.cases and arrow != "..|>":
                covered.add(b)
            else:
                raise ValueError(f"{where} 无效引用 {a} {arrow} {b}")
        try:
            graph.prepare()
        except CycleError as exc:
            raise ValueError("组件依赖环 " + " → ".join(exc.args[1])) from exc
        for a, _, b in self.relations:
            src, dst = (self.by_path[self.classes[x].module] for x in (a, b))
            if src != dst and (src, dst) not in self.dependencies:
                raise ValueError(f"{a} → {b} 缺少组件依赖 {src} → {dst}")
        if missing := self.cases - covered:
            raise ValueError(f"缺少参与者关联 {sorted(missing)}")
        if missing := self.cases ^ self.sequences.keys():
            raise ValueError(f"用例和时序图名称不一致 {sorted(missing)}")
        self.participants = {case: self.flow(*value) for case, value in self.sequences.items()}

    def flow(self, rel, rows):
        people, blocks, calls = set(), [], 0
        for n, line in rows:
            where = f"{rel}:{n}"
            if m := re.fullmatch(rf"(actor|participant) ({ID})", line):
                if m[2] not in (self.actors if m[1] == "actor" else self.classes):
                    raise ValueError(f"{where} 未声明 {m[2]}")
                people.add(m[2])
            elif m := re.fullmatch(rf"({ID})\s*(->|-->)\s*({ID})\s*:\s*(.+)", line):
                a, arrow, b, message = m.groups()
                for key in (a, b):
                    if key not in self.actors and key not in self.classes:
                        raise ValueError(f"{where} 未声明 {key}")
                    people.add(key)
                if arrow == "->":
                    method = message.partition("(")[0].strip()
                    member = self.classes[b].members.get(method, "") if b in self.classes else ""
                    if "(" not in member or not re.fullmatch(rf"{ID}\(.*\)", message):
                        raise ValueError(f"{where} 类图未声明调用 {b}.{message}")
                    calls += 1
            elif m := re.fullmatch(r"(alt|opt|loop|group|par) .+", line):
                blocks.append(m[1])
            elif line == "end" and blocks:
                blocks.pop()
            elif not (line.startswith("else") and blocks and blocks[-1] in ("alt", "par")):
                raise ValueError(f"{where} 无效时序语句 {line}")
        if blocks or not calls:
            raise ValueError(f"{rel} 缺少 end 或方法调用")
        return people

    def impact(self, target):
        keys = {target} & self.origins.keys()
        keys.update(k for k, c in self.classes.items() if target in (c.file, c.name))
        keys.update(k for k, v in self.origins.items() if target == v)
        keys.update(k for k, (rel, _) in self.sequences.items() if rel == target)
        if target in self.by_path:
            keys.add(self.by_path[target])
        if not keys:
            raise ValueError(f"未找到设计元素 {target}")
        refs = list(self.dependencies) + [(a, b) for a, _, b in self.relations]
        refs += [(k, self.by_path[c.module]) for k, c in self.classes.items()]
        refs += [(case, member) for case, members in self.participants.items() for member in members]
        while more := {a for a, b in refs if b in keys} - keys:
            keys.update(more)
        for case in keys & self.cases:
            keys.update(self.participants[case])
        keys.update({self.by_path[self.classes[k].module] for k in keys & self.classes.keys()})
        for key in sorted(keys):
            source = self.classes[key].file if key in self.classes else self.modules.get(key, "")
            scenario = self.sequences[key][0] if key in self.sequences else ""
            print(f"{key}  {self.origins[key]}  {source or scenario}".rstrip())
