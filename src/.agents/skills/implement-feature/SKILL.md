---
name: implement-feature
description: >-
  Use this skill whenever adding a new feature, creating a new module, adding an
  endpoint/command, or making cross-layer architectural changes in this repository.
  Enforces the strict inside-out (W0-W6) workflow, test-first domain/app verification,
  and architecture guard checks defined in docs/ARCHITECTURE.md.
---

# 按架构规范分步实现功能（W0–W6）

本技能强制按**从内到外、逐层验证**的顺序开发，避免跨层污染、贫血模型与返工。
完整规则见 `docs/ARCHITECTURE.md`（简称 `SPEC`）。

---

## W0. 范围与变更计划（写代码前必做）

先读受影响模块现有的 `facade`、`domain/ports`、`apps/` 装配代码，然后输出简短计划：

1. **归属模块**：放入哪个 `modules/<m>/`？（禁止把业务写进 `platform/`、`kernel/` 或 `apps/`）
2. **端口变更**：`domain/ports` 需要新增/修改哪些接口方法与领域错误？是否需要事务（UnitOfWork）？
3. **跨模块依赖**：是否需要调用其他模块？若是，说明在本模块 `domain/ports` 定义的窄接口 + `infra` 适配器映射。
4. **文件清单**：按 `protocol → domain → app → infra → api → facade → apps → web` 列出拟新增/修改文件，并核对后缀符合 `SPEC §6`（按动词拆分，保持职责明确）。

> 若改动涉及修改受保护文件或需要打破任一条规则，**立刻停止并请人类裁决（X6）**。

---

## W1. 契约先行（仅当涉及外部 API / 事件格式变更）

1. 在 `protocol/` 中新增或更新 Schema / Proto / OpenAPI。
2. 运行代码生成脚本更新契约类型（禁止手改生成产物）。

---

## W2. 领域层 `domain/` + 领域单元测试（先写/同写测试）

1. 在 `modules/<m>/domain/` 实现：
   - 实体与值对象（把不变量校验和状态转换封装在类型方法中，拒绝贫血 struct）
   - 业务规则（`Policy` / `Rule`）、领域事件（`Event`）、领域错误枚举
   - 出站端口接口（`Repository` / 能力接口 / 事务端口）
2. **硬检查**：此阶段绝不 import 任何框架、DB 驱动、HTTP 客户端、异步运行时、环境变量、`app/infra/api`。
3. 为实体不变量、边界值、状态机非法转换编写**纯单元测试（零 IO）**并跑绿。
4. 运行 `python tools/arch_check.py --changed HEAD`，确保零错误后再进入 W3。

---

## W3. 应用层 `app/` + 内存 Fake 用例测试

1. 每个业务动词建一个独立 `UseCase` 文件，定义其 `Command/Query` 与 `Result` 类型。
2. `UseCase` 构造函数只接收 `domain/ports` 接口（及 `kernel` 原语），**不出现任何 `infra` 具体类型**。
3. 为本模块端口编写或复用内存 Fake（如 `MemXxxRepository`），编写用例测试覆盖：
   - 主流程成功
   - 领域规则拒绝分支
   - 端口返回错误/不存在/冲突分支
   - 事务原子性（如适用）
4. 跑绿全部 `domain` + `app` 测试，运行 `python tools/arch_check.py --changed HEAD` 通过后再进入 W4。

---

## W4. 基础设施层 `infra/` + 集成测试

1. 在 `modules/<m>/infra/` 实现 W2 定义的端口：
   - 通过构造参数接收 `platform` 的通用设施（连接池 / HTTP 客户端 / 总线句柄）
   - 独立定义持久化模型（Row / ORM / Wire struct）+ `Mapper` 双向转换，**严禁直接把 ORM Model 暴露成领域实体**
   - 在边界捕获驱动/第三方错误，翻译为 `domain` 领域错误（如唯一键冲突 → `AlreadyExists`）
2. 若需同步调用其他模块：在本层写薄适配器 import 对方 `facade`，实现本模块 `domain/ports` 的窄接口。
3. 编写集成测试（临时 SQLite / testcontainers / 录制 fixture），验证真实持久化、映射与错误翻译。
4. 跑绿集成测试，运行 `python tools/arch_check.py --changed HEAD` 通过后再进入 W5。

---

## W5. 入站适配与组装根 `api/` → `facade` → `apps/`（→ `web/`）

1. `modules/<m>/api/`：解析请求 DTO → 校验格式 → 构造 `app` Command → 调用 `UseCase` → 将 `Result`/`DomainError` 映射为响应 DTO 与协议状态码。**禁止包含业务判断或直接查库。**
2. `modules/<m>/facade`（模块根文件）：只暴露对外最小公开面与本模块装配函数。
3. `apps/<bin>/`：在组装根读取配置、实例化 `platform`、将 `infra` 注入 `app`、把 `api` 注册到路由/CLI/消费者。
4. 若涉及前端：在 `web/src/features/<m>/` 中按 `api.ts → model/ → ui/ → index.ts` 实现，并仅在 `web/src/pages/` 挂载，禁止横向 import 其他 feature。
5. 跑通 API 契约测试 / 端到端测试。

---

## W6. 终检门禁（完成前必过）

依次执行并确认全部退出码为 0：

1. `python tools/arch_check.py`（全量检查，含 D4 循环依赖检测）
2. 项目语言 linter / 静态分析 / 类型检查（零抑制注释）
3. 全量单元测试与相关集成测试
4. `git status` 复核：确认未改动任何受保护文件、未遗留临时文件、未引入无关重构

全部通过后，向用户汇报：改动文件按层分组清单、运行过的验证命令及结果。
