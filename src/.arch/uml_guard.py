"""Project-owned diagrams, local design lock and review fingerprints."""
import hashlib
import json
import subprocess

from uml import Design

LOCK = ".arch/.state/design"
EDITING = "editing"


def diagrams(root):
    folder = root / "architecture"
    if not (folder / "components.puml").is_file():
        return []
    files = sorted(folder.rglob("*.puml"))
    if any(path.resolve() != path for path in files):
        raise ValueError("UML 文件应位于项目内，不使用符号链接")
    return files


def digest(root, files):
    value = hashlib.sha256()
    for file in sorted(files):
        value.update(file.relative_to(root).as_posix().encode() + b"\0")
        value.update(hashlib.sha256(file.read_bytes()).digest())
    return value.hexdigest()


def snapshot(root, files):
    return {f.relative_to(root).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}


def baseline(root, files):
    """A fresh checkout inherits its tracked diagrams. Local locks also work without Git."""
    lock = root / LOCK
    if lock.exists():
        return json.loads(lock.read_text(encoding="ascii"))
    if not files and not (root / "architecture").exists() and not (root / ".git").exists():
        return ""
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.DEVNULL, timeout=5)
    try:
        tracked = {p for p in git("ls-tree", "-r", "--name-only", "-z", "HEAD", "--", "architecture").split(b"\0")
                   if p.endswith(b".puml")}
        if b"architecture/components.puml" not in tracked:
            return ""
        if (tracked != {p.relative_to(root).as_posix().encode() for p in files} or
                git("diff", "--name-only", "HEAD", "--", "architecture/*.puml")):
            return "modified"
        return snapshot(root, files)
    except (OSError, subprocess.SubprocessError):
        return ""


def write_lock(root, value):
    path = root / LOCK
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(value), encoding="ascii")


def edit_guard(checker, rel):
    root = checker.root
    diagram = rel.startswith("architecture/") and rel.endswith(".puml")
    if not diagram and not (checker.classify(rel) or (None, None))[1]:
        return ""
    files = diagrams(root)
    locked = baseline(root, files)
    if diagram:
        if locked and locked != EDITING:
            return "UML 已锁定。先说明影响并取得维护者确认，再运行 python .arch/arch_check.py --revise-design。"
    elif files or locked or checker.cfg["uml"]["required"]:
        if not files or locked != snapshot(root, files):
            return "请先由 AI 设计或核对四种 UML，再运行 python .arch/arch_check.py --lock-design。"
    return ""


def prepare(checker, args):
    root = checker.root
    files = diagrams(root)
    if args.revise_design:
        write_lock(root, EDITING)
        print("设计可编辑。实现前请重新 --lock-design。")
        return
    locked = baseline(root, files)
    if not files and not (locked or args.design or args.lock_design or args.impact):
        return
    fingerprint = snapshot(root, files)
    if locked and locked not in (EDITING, fingerprint) and not (args.design or args.impact):
        changed = sorted({p for p, _ in locked.items() ^ fingerprint.items()}) if isinstance(locked, dict) else ["architecture/"]
        raise ValueError(f"已锁定的 UML 有修改或删除 {changed}。请恢复，或确认变更后 --revise-design 再 --lock-design。")
    design = Design(checker, files)
    if args.impact:
        design.impact(args.impact.replace("\\", "/"))
    elif args.lock_design:
        write_lock(root, fingerprint)
        print("UML 设计已锁定")
    elif args.design:
        print("UML 设计通过")
    elif locked == EDITING:
        raise ValueError("设计尚在修改，实施前请 --lock-design")
    else:
        checker.design = design
