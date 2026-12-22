"""Resolve the shared Arch-Guard policy for the checker, installer and hooks."""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

RULES = {"D1": "dependencies", "D2": "cross_module", "D3": "forbidden_imports",
         "D4": "cycles", "N1": "naming", "S1": "size", "Q1": "suppressions"}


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
    compiled = []
    for pattern in patterns:
        try:
            compiled.append(re.compile("^" + _glob(pattern) + "$"))
        except (ValueError, re.error) as exc:
            raise ValueError(f"无效的路径模式 {pattern!r}: {exc}") from exc
    return compiled


def matches_any(regs: list[re.Pattern], rel: str) -> bool:
    return any(r.match(rel) for r in regs)


def strings(items):
    return isinstance(items, list) and all(isinstance(item, str) for item in items)


def merge_layers(base, changes):
    if not isinstance(changes, list):
        raise ValueError("请使用 [[layers]] 定义层")
    by_name = {layer["name"]: layer for layer in base}
    seen = set()
    for entry in changes:
        if not isinstance(entry, dict) or set(entry) != {"name", "paths"}:
            raise ValueError("每个 [[layers]] 需要 name 和 paths")
        name = entry["name"]
        if not isinstance(name, str) or not name or name in seen or not strings(entry["paths"]):
            raise ValueError(f"layers 名称重复或路径无效：{name}")
        seen.add(name)
        by_name[name] = entry
    return list(by_name.values())


def merge(table, overrides, prefix=""):
    """Merge keys recursively. Arrays replace a value, except layers keyed by name."""
    for key, value in overrides.items():
        field = prefix + key
        if field == "layers":
            table[key] = merge_layers(table[key], value)
            continue
        if key not in table:
            if prefix in ("allow.", "forbid_imports.", "import_groups."):
                table[key] = []
            elif prefix == "resolve.ts_aliases." or field in ("naming.banned_file_stem", "naming.banned_type"):
                table[key] = ""
            else:
                raise ValueError(f"未知配置项 {field}")
        if type(value) is not type(table[key]):
            raise ValueError(f"{field} 类型错误，应为 {type(table[key]).__name__}")
        if isinstance(value, dict):
            merge(table[key], value, field + ".")
        elif isinstance(value, list) and field != "gate.commands" and not strings(value):
            raise ValueError(f"{field} 应为字符串列表")
        else:
            table[key] = value


def apply_layout(cfg, profile):
    project = cfg["project"]
    layers = {layer["name"]: layer["paths"] for layer in cfg["layers"]}
    scope = cfg["naming"]["scope"]
    for key in ("modules", "apps", "web"):
        value = (project[key] or profile.get(key, "")).rstrip("/")
        if value.startswith("/") or "\\" in value or ".." in value.split("/"):
            raise ValueError(f"project.{key} 应相对项目根目录，使用 / 分隔")
        project[key] = value
    modules = project["modules"]
    if modules:
        prefix = "" if modules == "." else modules + "/"
        root = prefix + "{module}"
        scope.append(prefix + "**")
        for name in ("domain", "usecases", "infra", "api"):
            paths = layers[name]
            paths.append(root + "/{,src/,internal/}" + name + "{/**,.*}")
            if project["language"] == "rust":
                # Capture only the business identifier in crates/auth-domain/src.
                paths.insert(0, root + "-" + name + "/src/**")
        layers["facade"].extend([root, root + "/*", root + "/src/*"])
    if project["apps"]:
        layers["apps"].append(project["apps"] + "/**")
    if project["web"]:
        src = "src/" if project["web"] == "." else project["web"] + "/src/"
        for name, path in (("app", "app"), ("pages", "pages"), ("feature", "features/{module}"),
                           ("shared", "shared")):
            layers["web_" + name].append(src + path + "/**")
        cfg["resolve"]["ts_aliases"]["@/"] = src
        scope.append(src + "**")


def validate(cfg):
    for key, level in cfg["rules"].items():
        if level not in ("error", "warn", "off"):
            raise ValueError(f"rules.{key} 应为 error、warn 或 off")
    for key, limit in cfg["limits"].items():
        if key == "file_lines" and limit < 1:
            raise ValueError("limits.file_lines 必须是正整数")
        if limit < -1:
            raise ValueError(f"limits.{key} 应为正整数或 -1（关闭）")
    gate = cfg["gate"]
    if gate["max_retries"] < 1:
        raise ValueError("gate.max_retries 必须是正整数")
    if not 1 <= gate["timeout"] <= 540:
        raise ValueError("gate.timeout 应为 1 至 540 秒")
    if any(not strings(cmd) or not cmd or not cmd[0].strip() for cmd in gate["commands"]):
        raise ValueError("gate.commands 中每条命令应为非空参数数组")
    if any(not word.strip() for word in cfg["naming"]["banned"]):
        raise ValueError("naming.banned 不能包含空词")
    names = {layer["name"] for layer in cfg["layers"]}
    for name, targets in cfg["allow"].items():
        if name not in names or set(targets) - names - {"*"}:
            raise ValueError(f"allow.{name} 引用了未定义的层")
    for key, items in cfg["cross_module"].items():
        if set(items) - names:
            raise ValueError(f"cross_module.{key} 引用了未定义的层")
    for name, items in cfg["forbid_imports"].items():
        if name not in names or any(x.startswith("@") and x[1:] not in cfg["import_groups"] for x in items):
            raise ValueError(f"forbid_imports.{name} 引用了未定义的层或库组")
    for layer in cfg["layers"]:
        compile_globs(layer["paths"])
    for section, key in (("scan", "exclude_files"), ("scan", "test_globs"), ("naming", "scope"),
                         ("size", "scope"), ("suppressions", "allow_files"), ("protection", "additional_paths")):
        compile_globs(cfg[section][key])
    for section, key in (("naming", "banned_file_stem"), ("naming", "banned_type"), ("suppressions", "pattern")):
        try:
            re.compile(cfg[section].get(key, ""))
        except re.error as exc:
            raise ValueError(f"{section}.{key} 正则表达式无效：{exc}") from exc


def resolve(defaults, overrides):
    """Use a fresh defaults document on every invocation, including installation."""
    cfg = tomllib.loads(defaults.lstrip("\ufeff"))
    profiles = cfg.pop("profiles")
    changes = tomllib.loads(overrides.lstrip("\ufeff"))
    merge(cfg, {"project": changes.pop("project", {})})
    language = cfg["project"]["language"]
    if language not in profiles:
        raise ValueError(f"project.language 仅支持 {', '.join(profiles)}")
    apply_layout(cfg, profiles[language])
    merge(cfg, changes)
    for path in cfg["scan"]["exclude"]:
        cfg["scan"]["exclude_files"].append(path + "**" if path.endswith("/") else path)
    validate(cfg)
    return cfg


def load(directory: Path, override: Path | None = None):
    default_path = directory / "defaults.toml"
    config_path = override or directory / "config.toml"
    try:
        return resolve(default_path.read_text(encoding="utf-8"), config_path.read_text(encoding="utf-8"))
    except (ValueError, OSError, re.error, KeyError, TypeError) as exc:
        raise ValueError(f"{config_path}（默认规则 {default_path}）: {exc}") from exc
