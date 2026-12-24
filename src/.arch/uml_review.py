"""A local receipt from a subagent event, never from the main Stop message."""
import json
import re

import uml_guard

REPORT = re.compile(r"ARCH_REVIEW ([a-f0-9]{64}) (PASS|FAIL|UNVERIFIED) (\S.*)", re.S)
RECEIPT = ".arch/.state/review.json"


def fingerprint(checker, extensions):
    root = checker.root
    inputs = {f for f in checker.walk() if f.suffix.lower() in extensions or
              f.name in ("arch-tasks.toml", "Cargo.toml", "Cargo.lock", "go.mod", "package.json",
                         "pyproject.toml") or f.suffix in {".proto", ".sql"}}
    inputs.update(uml_guard.diagrams(root))
    inputs.update(root / ".arch" / name for name in ("config.toml", "defaults.toml", "ARCHITECTURE.md"))
    return uml_guard.digest(root, inputs)


def read(root):
    path = root / RECEIPT
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def write(root, record):
    path = root / RECEIPT
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")


def check(checker, extensions):
    files = uml_guard.diagrams(checker.root)
    if not files:
        return ""
    if uml_guard.baseline(checker.root, files) != uml_guard.snapshot(checker.root, files):
        return "请先校验并锁定设计 python .arch/arch_check.py --lock-design"
    token = fingerprint(checker, extensions)
    record = read(checker.root)
    if record.get("snapshot") != token:
        record = {"snapshot": token, "verdict": "UNVERIFIED"}
        write(checker.root, record)
    if record.get("verdict") == "PASS" and record.get("agent") and record.get("evidence"):
        return ""
    return (f"独立审查 {record.get('verdict', 'UNVERIFIED')} {record.get('evidence', '')}\n"
            "请派发只读子智能体，提供原始需求、相关 UML、计划、代码差异和测试结果。"
            "按 .arch/UML.md 逐项核对用例与时序。禁止主线程代签。"
            "子智能体最后仅返回以下格式，按实际情况选择 PASS、FAIL 或 UNVERIFIED，写明具体证据。"
            "Antigravity 子智能体用 send_message 回传。\n"
            f"ARCH_REVIEW {token} <结论> <用例、文件位置和测试依据>")


def receive(root, agent, message):
    if not agent or not isinstance(message, str) or not (m := REPORT.fullmatch(message.strip())):
        return
    record = read(root)
    if record.get("snapshot") == m[1]:
        write(root, dict(record, agent=agent, verdict=m[2], evidence=m[3][:1500]))
