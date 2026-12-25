# Arch-Guard

面向 **Rust Cargo Workspace** 模块化单体的轻量架构守卫，只补齐 `rustc` 与 `clippy` 管不到的最后 4 件事，让开发者和 AI 编程助手（Antigravity、Codex、Claude Code）敢于像油画一样边写边重构，同时绝不写穿边界。

- **零第三方依赖、零文档负担**：仅需 Python 3.11+ 标准库，不引入任务表、文档映射或重型流程。
- **只守 4 件确定性硬边界**：① 单 crate 内分层与 `domain` 零 IO；② 宏观功能层单向依赖（可选 1 张 `architecture/components.mmd`）；③ 防 AI 逃逸检查（禁 `#[allow]`、保护配置与旧测试、`Stop` 自动跑门禁）；④ 单文件非空行上限防膨胀。
- **先薄后厚、边写边改**：新模块从单文件层起步，不预先空建整套骨架；编码中发现边界别扭时鼓励当场修改构图草图，核心业务不变量落成自动化测试而非靠长篇文档同步。

---

## 目录结构（Rust Workspace）

基于 Rust Cargo Virtual Workspace 与模块化单体社区实践，按**部署入口 / 共享底座 / 垂直业务**三层切分，每个子目录均为独立 crate：

```text
shop-platform/
├── Cargo.toml                  # Virtual Workspace（统一 members、workspace.dependencies 与 workspace.lints）
├── AGENTS.md                   # AI 开发约定入口（安装器写入）
├── .arch/                      # 架构规范、守卫脚本、项目配置与钩子（安装器写入）
├── architecture/               # （可选，--uml）仅存放 components.mmd（Mermaid 包/部件图）
├── tests/                      # 跨模块 E2E 集成测试
├── apps/                       # 【部署入口层】只放带 main.rs 的可执行二进制 crate（唯一组装根）
│   ├── server/                 # HTTP / SSE / gRPC 主服务
│   └── worker/                 # 异步通知与对账后台进程
├── crates/                     # 【底座与契约层】跨业务共享的纯库 crate
│   ├── protocol/               # 对外 API DTO、事件协议、Protobuf / OpenAPI 定义
│   ├── kernel/                 # 强类型 ID、通用错误、AuthContext、EventBus trait（零 IO、零业务）
│   └── platform/               # DB 连接池、Axum 中间件、Tracing、外部 HTTP 客户端底座（零业务）
└── modules/                    # 【垂直业务层】每个目录都是独立 library crate
    ├── auth/
    │   ├── Cargo.toml
    │   └── src/
    │       ├── lib.rs          # facade：模块唯一公开面与装配入口
    │       ├── domain/         # 实体、值对象、业务规则、领域事件、错误、端口 trait（纯内存零 IO）
    │       ├── usecases/       # 单动词用例编排（只依赖 domain + kernel）
    │       ├── infra/          # 端口实现（DB/缓存/第三方/跨模块适配）、Row 与 Mapper
    │       └── api/            # 入站适配（Axum handler / 消费者，DTO 校验与错误映射）
    ├── catalog/
    ├── inventory/
    ├── order/
    └── shipping/
```

> 小模块可直接用单文件层（`src/{domain,usecases,infra,api}.rs`）；极简模块可先不分层，直接放 `src/lib.rs` 与内部 `.rs` 文件。

### 目录职责与依赖方向

```mermaid
flowchart LR
    apps["apps/* · 组装根"] --> api["api · 入站适配"]
    apps --> infra["infra · 出站适配"]
    api --> usecases["usecases · 用例编排"]
    usecases --> domain["domain · 规则与端口"]
    infra --> domain
    infra --> platform["crates/platform · 技术底座"]
    domain --> kernel["crates/kernel · 共享原语"]
    api --> protocol["crates/protocol · 外部契约"]
```

| 路径 | 职责 | 依赖规则 |
|---|---|---|
| `apps/*` | 读 `config/`、建 `platform`、装配 `modules/*`、启停 | 可依赖全部 crate，只做装配不写业务 |
| `crates/protocol` | 对外 DTO / 事件协议 / IDL 生成物 | 不依赖内部业务与技术底座 |
| `crates/kernel` | 无业务语义、无 IO 的跨模块共享原语 | 仅依赖标准库与纯数据 crate |
| `crates/platform` | 连接池、HTTP 壳、日志追踪、外部客户端底座 | 仅可依赖 `kernel`，永不依赖 `modules/*` |
| `modules/<biz>/src/domain` | 实体不变量、值对象、规则、错误、端口 trait | 仅依赖 `kernel`；禁 IO、框架与异步运行时 |
| `modules/<biz>/src/usecases` | 编排领域与端口、界定事务边界 | 仅依赖 `domain`、`kernel`；禁具体 IO 驱动与框架 |
| `modules/<biz>/src/infra` | 实现端口、SQL/映射、驱动错误翻译、跨模块适配 | 依赖 `domain`、`kernel`、`platform`、`protocol`；可访问他模块 `lib.rs` |
| `modules/<biz>/src/api` | 解析 DTO、调 `usecases`、映射响应与状态码 | 依赖 `usecases`、`domain`、`kernel`、`platform`、`protocol` |
| `modules/<biz>/src/lib.rs` | 模块 `facade`：导出最小公开接口与装配函数 | 跨模块调用的唯一合法入口 |

详细规范见 [src/.arch/ARCHITECTURE.md](src/.arch/ARCHITECTURE.md)。

---

## 快速开始

需要 Python 3.11+（仅标准库），增量检查与保护已提交测试需要 Git。

### 1. 安装或升级

```sh
# 初始化到目标 Rust 项目（默认接入 Antigravity、Codex、Claude Code）
python install.py init ../my-rust-app

# 仅接入指定客户端，或开启包/部件图约束
python install.py init ../my-rust-app --agent codex --agent claude --uml

# 升级已有项目（保留 .arch/config.toml 与 architecture/）
python install.py upgrade ../my-rust-app
```

安装器在目标项目写入 `AGENTS.md`（受管区块）、`CLAUDE.md`（启用 Claude 时）、`.arch/` 及各客户端钩子与 `implement-feature` 技能，不会复制源仓库的 `.git`。

### 2. 运行检查

```sh
cd ../my-rust-app
python .arch/arch_check.py --explain modules/auth/src/domain/user.rs  # 查看归属与导入解析
python .arch/arch_check.py --changed HEAD                             # 增量检查
python .arch/arch_check.py                                            # 全量检查（含模块环）
```

### 3. 在 `.arch/config.toml` 接入 Cargo / Clippy

函数行数、参数数量、圈复杂度、`unwrap_used` 等交给 Rust 官方 `[workspace.lints.clippy]`，在 `.arch/config.toml` 的 `[gate]` 中把 Clippy 和测试挂进终检门禁即可：

```toml
[gate]
commands = [
  ["cargo", "clippy", "--workspace", "--all-targets", "--", "-D", "warnings"],
  ["cargo", "test", "--workspace"],
]
```

---

## 包/部件图（可选 `--uml`，Mermaid）

只需维护一张 **`architecture/components.mmd`**。磁盘上 `modules/*` 保持扁平，但在图中用 Mermaid `subgraph` 划分**逻辑功能层**（如订单编排层、履约配送层、商品与库存层、基础身份层）并用箭头指定允许的依赖方向，避免架构退化。完整示例见 [src/.arch/UML.md](src/.arch/UML.md)。

```mermaid
flowchart TD
  subgraph OrderLayer["订单编排层"]
    Order["modules/order"]
  end
  subgraph FulfillmentLayer["履约配送层"]
    Shipping["modules/shipping"]
  end
  subgraph GoodsLayer["商品与库存层"]
    Catalog["modules/catalog"]
    Inventory["modules/inventory"]
  end
  subgraph IdentityLayer["基础身份层"]
    Auth["modules/auth"]
  end

  OrderLayer -->|创建发货单| FulfillmentLayer
  OrderLayer -->|查价与预占库存| GoodsLayer
  OrderLayer -->|校验用户身份| IdentityLayer
  FulfillmentLayer -->|核对出库库存| GoodsLayer
```

```sh
python .arch/arch_check.py --design         # 仅校验包/部件图语法与包/组件两级无环
```

启用后（零手动状态、按事实触发）：① `architecture/components.mmd` 是轻草图而非死水泥，编码中发现划分不合理时可随时经维护者确认调整；② 代码里已实现的 `modules/*` 须在图中归属到对应功能包（规划中未开工的模块不报错）；③ 跨模块引用须符合图中的单向依赖；④ 纯讨论或改图时 `Stop` 不跑代码门禁，改了 `.rs` / `Cargo.toml` 自动触发全量检查。

---

## 静态检查与客户端钩子

- **检查项**：`Depend.Layer`（层间依赖）、`Depend.CrossModule`（跨模块边界）、`Depend.ForbiddenImport`（层内禁 IO/框架/异步运行时）、`Depend.Cycle`（模块循环）、`Size.FileLines`（单文件非空行上限）、`Lint.NoSuppression`（生产代码禁 `#[allow(...)]`，自动跳过 `#[cfg(test)] mod` 内联单测与 `tests/`）、`Layout.NoNestedLayer`（禁层嵌套）、`Diagram.Component`（包/部件图）。
- **客户端钩子**（共享 `.arch/hooks/core.py`）：

| 客户端 | 配置文件 | 编辑前保护 | 事中增量反馈 | 终检门禁（Stop） |
|---|---|---|---|---|
| Antigravity | `.agents/hooks.json` | 受保护配置 / 旧测试 / 架构图请求确认 | `PreInvocation` | `continue` |
| Codex | `.codex/hooks.json` | 拦截受保护路径的 `apply_patch` | `PostToolUse` | `block` |
| Claude Code | `.claude/settings.json` | 编辑工具请求确认 | `PostToolUse` | `block` |

回归测试：`python -m unittest discover -s tests -v`。

[MIT License](LICENSE)
