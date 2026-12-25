# Rust Workspace 模块化架构规范

> 适用范围：中长期演进的 Rust 业务/IO 密集型服务与工具。
> 理念：**边界硬、细节轻、允许边写边改**。本规范与 `.arch/arch_check.py` 只守 `rustc` 与 `clippy` 管不到的硬边界；拒绝过早设计——先按当下真实需求写最小单文件层，复杂度长出来再拆目录；核心业务不变量落成自动化测试（活规格），长篇前期设计文档只作参考草稿，不强求与代码逐行同步。

---

## §1 目录结构与检查规则

```text
project/
├── Cargo.toml              # Virtual Workspace（统一 members、dependencies 与 lints）
├── config/                 # 运行期配置
├── migrations/             # 数据库迁移脚本
├── tests/                  # 跨模块 E2E 集成测试
├── apps/                   # 【部署入口层】可执行 binary crate（唯一组装根）
│   ├── server/             # HTTP/SSE/gRPC 服务
│   └── worker/             # 异步后台进程
├── crates/                 # 【底座与契约层】跨业务共享纯库
│   ├── protocol/           # 对外 DTO、SSE 事件协议、Protobuf/OpenAPI
│   ├── kernel/             # 强类型 ID、通用错误、AuthContext、EventBus trait（零 IO、零业务）
│   └── platform/           # DB 连接池、Axum 中间件、Tracing、外部网关底座（零业务）
└── modules/                # 【垂直业务层】每个目录是独立 library crate
    └── <biz>/
        ├── Cargo.toml
        └── src/
            ├── lib.rs      # facade：最小公开面与装配入口
            ├── domain/     # 实体、值对象、规则、错误、端口 trait（纯内存零 IO）
            ├── usecases/   # 单动词用例编排
            ├── infra/      # 端口实现（DB/缓存/第三方/跨模块适配）、Row 与 Mapper
            └── api/        # 入站适配（Axum handler / 消费者，DTO 转换与错误映射）
```

> 小模块可用单文件层（`src/{domain,usecases,infra,api}.rs`）；极简模块可先不分层（直接 `src/lib.rs` + 内部模块）。禁止在模块内嵌套层目录。

| 规则名 | 说明 |
|---|---|
| `Depend.Layer` | 层间静态依赖向内，组装根注入实现（§3） |
| `Depend.CrossModule` | 跨模块只允许 `infra`/`api`/`lib.rs` 访问对方 `lib.rs` 公开导出（§5） |
| `Depend.ForbiddenImport` | `domain` 禁 IO/框架/异步运行时；`usecases` 禁具体 IO 驱动与框架（§2、§4） |
| `Depend.Cycle` | 模块依赖图为 DAG，零循环（全量检查） |
| `Size.FileLines` | 非测试 `.rs` 文件默认 ≤ 400 非空行；函数/参数/复杂度由 Clippy 约束（§6） |
| `Lint.NoSuppression` | 生产代码禁止 `#[allow(...)]` / `#![allow(...)]`（自动豁免 `#[cfg(test)]` 与 `tests/`） |
| `Layout.NoNestedLayer` | 模块内部禁止层目录嵌套 |
| `Diagram.Component` | 启用时，在 Mermaid `architecture/components.mmd` 中把扁平 `modules/*` 划分到逻辑功能包并声明单向依赖箭头 |

---

## §2 模块内五层职责

1. **`domain/`（核心业务层，纯内存零 IO）**
   - **值对象**构造即合法（`Email::parse`）；**实体**通过方法守卫不变量并产出领域事件；**领域错误**用 `thiserror` 表达业务失败，不出现 HTTP/SQL 状态码。
   - **`ports`** 定义所需外部能力 trait（`UserRepository`、`PasswordHasher`、`AuthUnitOfWork`），签名仅使用 `domain`、`kernel` 与标准库类型。
2. **`usecases/`（用例编排层）**
   - 每个业务动词一个结构体（`LoginUser`、`RegisterUser`），构造注入端口 trait（泛型或 `Arc<dyn Trait>`）。
   - 固定步骤：加载实体 → 调用领域方法 → 在事务端口内保存与发事件 → 返回结果。
3. **`infra/`（出站适配器层）**
   - 实现 `domain` 端口，持有注入的 `crates/platform` 句柄（连接池 / HTTP 客户端 / 总线）。
   - 独立维护存储行结构体（`UserRow`）与 `Mapper`（`Row ↔ Entity`）；在边界捕获驱动错误，翻译为领域错误或脱敏基础设施错误。
4. **`api/`（入站适配器层）**
   - 薄三步：解析校验 `protocol` 请求 DTO → 调 `usecases` → 映射响应 DTO 与协议状态码。
5. **`lib.rs`（`facade`）**
   - 仅 `pub use` 极简公开接口与模块装配函数，内部各层保持 `mod` / `pub(crate)` 私有。

---

## §3 依赖方向与依赖反转（`Depend.Layer`）

```text
运行时调用方向： api ──▶ usecases ──▶ (domain trait) ──多态派发──▶ infra ──▶ crates/platform
代码 use 方向：  api ──▶ usecases ──▶ domain ◀──────────────────── infra ──▶ crates/platform
                                         ▲
                              依赖在这里反转（DIP）
```

| 源层 \ 目标层 | `protocol` | `kernel` | `platform` | `domain` | `usecases` | `infra` | `api` | `facade` |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **`protocol`** | ✅ | — | — | — | — | — | — | — |
| **`kernel`** | — | ✅ | — | — | — | — | — | — |
| **`platform`** | — | ✅ | ✅ | — | — | — | — | — |
| **`domain`** | — | ✅ | — | ✅ | — | — | — | — |
| **`usecases`** | — | ✅ | — | ✅ | ✅ | — | — | — |
| **`infra`** | ✅ | ✅ | ✅ | ✅ | — | ✅ | — | —* |
| **`api`** | ✅ | ✅ | ✅ | ✅ | ✅ | — | ✅ | —* |
| **`facade` / `apps`** | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |

*\*跨模块场景允许本模块 `infra`/`api`/`facade` 引用其他模块的 `facade`（`lib.rs` 公开导出）。*

---

## §4 `infra` 与 `crates/platform` 联动（数据库、事务与装配）

- **`crates/platform`**：业务无关，管理共享连接池、Axum 中间件、Tracing、通用事务句柄与外部网关底座，永不引用 `modules/*`。
- **`modules/<biz>/infra`**：持有注入的连接池句柄，独占本模块表（如 `auth_*`）与 SQL，完成 `Row ↔ Entity` 转换和错误翻译。
- **跨仓储事务**：在 `domain` 声明事务端口（如 `UnitOfWork` 闭包或事务范围 trait），由 `infra` 调用 `platform` 开启/提交/回滚真实事务，`usecases` 不接触 `sqlx::Transaction`。

```rust
// modules/auth/src/domain/ports.rs —— 纯抽象，零 sqlx / tokio 依赖
pub trait UserRepository: Send + Sync {
    fn find_by_email(&self, email: &Email) -> Result<Option<User>, AuthError>;
    fn save(&self, user: &User) -> Result<(), AuthError>;
}

// modules/auth/src/usecases/register.rs —— 只依赖 domain + kernel
pub struct RegisterUser<R: UserRepository> { repo: R }

// apps/server/src/main.rs —— 唯一组装根：读 config/ → 建 platform → 装配 modules
```

- **三套模型**：`crates/protocol`（DTO）≠ `domain`（Entity）≠ `infra`（Row），禁止混用。
- **唯一组装根 `apps/*`**：只有 `apps/` 读取 `config/` 与环境变量并向下注入强类型配置，业务层不直接调用 `std::env::var`。

---

## §5 跨模块协作与零循环（`Depend.CrossModule`、`Depend.Cycle`）

各模块独占数据库表，禁止跨模块 JOIN，依赖图保持无环：
1. **同步调用（防腐层）**：调用方在自己 `domain/ports` 定义窄 trait → `infra` 写适配器 `use target_mod::PublicFacade` 并做类型翻译 → `apps/` 注入。
2. **异步解耦（写操作首选）**：发布领域事件到 `crates/kernel` 定义的 `EventBus` → 目标模块 `api/` 消费者响应并调用本模块 `usecases`。

---

## §6 规模、错误翻译与测试

- **规模**：非测试单文件 ≤ 400 非空行（`Size.FileLines`）；函数行数、参数、圈复杂度、`unwrap_used` 通过根 `Cargo.toml` 的 `[workspace.lints.clippy]` 约束；按动词拆分用例，避免 `Manager`/`Helper`/`Util` 模糊大类。
- **错误翻译**：`infra` 捕驱动错转 `thiserror` 领域错或脱敏设施错 → `api` 统一映射为 HTTP/协议状态码；仅 `apps/*` 使用 `anyhow`。
- **分层测试**：
  - `domain`：`#[cfg(test)]` 纯内存单元测试（不变量、边界、拒绝路径）；
  - `usecases`：用内存 Fake 实现端口验证成功、失败与回滚分支；
  - `infra` / `api`：集成与契约测试；`tests/` 验证真实入口端到端装配。

---

## §7 Agent 交付红线

| 红线 | 要求 |
|---|---|
| **保护裁判** | `.arch/`、`AGENTS.md`、钩子配置、Clippy/CI 与已提交测试为只读，不得为通过检查修改它们 |
| **零逃逸属性（`Lint.NoSuppression`）** | 生产代码不加 `#[allow(...)]` / `#![allow(...)]`，修复根因 |
| **强类型边界** | 显式定义 DTO / Command / Entity / Row，不用 `serde_json::Value` 绕过边界契约 |
| **真实实现与测试** | 不用 `todo!()` / 删断言假装通过；修 Bug 先写复现失败测试再修 |
| **冲突停机** | 规则与需求真实冲突时立刻停止，说明冲突点与两个备选方案请维护者裁决 |
