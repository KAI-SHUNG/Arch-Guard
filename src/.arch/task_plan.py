"""Validate the current behavior plan without executing anything from it."""
import re
import tomllib
from graphlib import CycleError, TopologicalSorter
from pathlib import Path


def dependencies(name, task, tasks):
    if not name.strip() or re.fullmatch(r"[A-Za-z][-_]?\d*", name.strip()):
        raise ValueError(f"请用行为命名任务 {name!r}，例如 FeatureCreateItem")
    if not isinstance(task, dict):
        raise ValueError(f"{name} 应为任务表")
    unknown = task.keys() - {"accept", "depends_on", "red", "green"}
    if unknown:
        raise ValueError(f"{name} 未知字段 {', '.join(sorted(unknown))}")
    for field in ("accept", "red", "green"):
        if field == "accept" or field in task:
            if not isinstance(task.get(field), str) or not task[field].strip():
                raise ValueError(f"{name} 的 {field} 必须是非空文本")
    if "green" in task and "red" not in task:
        raise ValueError(f"{name} 缺少修改前的失败记录 red")
    deps = task.get("depends_on", [])
    if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
        raise ValueError(f"{name} 的 depends_on 应为任务名列表")
    for dep in deps:
        if dep not in tasks:
            raise ValueError(f"{name} 的前置任务 {dep!r} 不存在")
    return deps


def task_rows(path: Path, *, require_green: bool) -> list[str]:
    tasks = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    if not tasks:
        raise ValueError("清单中没有任务")
    graph = {name: dependencies(name, task, tasks) for name, task in tasks.items()}
    try:
        order = list(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ValueError("任务依赖循环 " + " → ".join(exc.args[1])) from exc

    rows = []
    for name in order:
        task = tasks[name]
        waiting = [dep for dep in graph[name] if "green" not in tasks[dep]]
        state = "等待" if waiting else "就绪"
        if "red" in task:
            if waiting:
                raise ValueError(f"{name} 不能开始，前置任务尚未通过 {', '.join(waiting)}")
            if require_green and "green" not in task:
                raise ValueError(f"{name} 只有失败记录，验收通过后补充 green")
            state = "已通过" if "green" in task else "进行中"
        reason = f"（依赖 {', '.join(waiting)}）" if waiting else ""
        rows.append(f"{state} {name}{reason}  {task['accept']}")
    return rows
