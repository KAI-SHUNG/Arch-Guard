# 仓库架构硬规则（AGENTS.md · v2）

> 完整规范：`docs/ARCHITECTURE.md`（约 250 行，简称 `SPEC`）；机器配置：`architecture.toml`；校验：`python tools/arch_check.py`。
> **跨层修改、新建模块或首次操作本仓库前，先读 `SPEC` 并按需激活 `implement-feature` 技能；单文件同层微调直接遵守本页规则并过门禁。**

## 1. 依赖方向铁律（D1–D4 · 详查 `SPEC §3–§5`）

```text
运行时调用： api ──▶ app ──▶ (domain 端口接口) ──多态派发──▶ infra ──▶ platform
代码 import：api ──▶ app ──▶ domain ◀─────────────────────── infra ──▶ platform
                               ▲
                     依赖在这里反转（DIP）
```

- **D1 分层**：`domain` 只依赖 `kernel`（充血实体/值对象/端口，纯内存）；`app` 只依赖 `domain + kernel`（单动词用例）；`infra` 实现 `domain` 端口并持有 `platform` 句柄（DB/事务经 `UnitOfWork` 闭包、三套模型经 `Mapper` 转换）；`api` 校验 DTO 调用 `app` 并映射错误；`platform` 零业务知识；唯一组装根为 `apps/`。
- **D2 跨模块**：每模块独占数据表；同步调用在本模块 `domain/ports` 定义窄接口，由 `infra` 适配器 import 对方 `facade`；写解耦用领域事件；前端 `web/src/features/*` 零互访。
- **D3 零 IO 边界**：`domain` 无 IO/框架/异步运行时/环境变量；`app` 无具体 IO 驱动与框架。
- **D4 零循环**：模块依赖图为 DAG。

## 2. 强制执行顺序（由内而外，W0–W6 · 详查 `SPEC §7`）

跨层或新增功能严格按序推进，**上一阶段测试与守卫未绿，不得进入下一阶段**：

1. **W0 计划**：先读目标模块 `facade`/`ports`/`apps`，列模块归属、端口签名与文件清单。
2. **W1 契约**（如有外部接口变更）：改 `protocol/` 并重新生成代码。
3. **W2 `domain/` + 纯单测**：先写不变量与边界测试，实现实体/值对象/规则/端口，跑绿 + `arch_check --changed`。
4. **W3 `app/` + 内存 Fake 用例测**：先写分支测试（含事务回滚），实现单动词 `UseCase`，跑绿 + `arch_check --changed`。
5. **W4 `infra/` + 集成测试**：实现端口、`Mapper` 与错误翻译，跑绿集成测试 + `arch_check --changed`。
6. **W5 `api/` → `facade` → `apps/`**：入站 DTO 映射、导出、组装根接线，跑通契约/e2e 测试。
7. **W6 终检**：`python tools/arch_check.py`（全量）+ 语言 linter + 全量测试全部退出码 0。

> 修 Bug 铁律：**先写复现失败测试，再修复，最后过门禁。**

## 3. 命名与规模底线（N1、S1 · 详查 `SPEC §6`）

- 文件与类型按 `<业务名><角色后缀>` 命名（`UseCase`/`Repository`/`Gateway`/`Handler`/`Mapper` 等）；不用 `Manager`/`Helper`/`Util`/`Common`/`Base`。
- 单文件 ≤ 400 非空行、单函数 ≤ 40 行、参数 ≤ 4、嵌套 ≤ 3、公开方法 ≤ 7、构造依赖 ≤ 5。

## 4. 红线（X1–X6 · 详查 `SPEC §8`）

- **X1** 受保护文件只读（`architecture.toml`、`tools/arch_check.py`、`AGENTS.md`、`docs/ARCHITECTURE.md`、`.agents/`、linter/CI、已提交测试）。
- **X2 (Q1)** 零抑制注释（不用 `#[allow]`/`//nolint`/`# noqa`/`# type: ignore`/`eslint-disable`/`@ts-ignore`）。
- **X3** 边界全程强类型，显式定义 `Command`/`Result`/`DTO`/`Row`。
- **X4** 完整实现并保留断言，不用 TODO/空实现/删断言过测试。
- **X5** 聚焦当前任务，新动词建新 `UseCase`，不顺手重构无关代码。
- **X6** 规则与需求真实冲突时**立即停机**，列出规则编号、原因与 2 个方案请人类裁决。
