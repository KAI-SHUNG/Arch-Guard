# 通用软件架构蓝图（跨语言 · 可伸缩 · 只增不改）

> 适用于 Rust / Go / C++ / Python，后端、CLI、桌面、服务均可；Web 前端作为独立子工程挂载。
> 核心思想：**顶层按业务切（垂直），模块内按职责分层（水平），依赖只向内。**

---

## 1. 四条铁律

| # | 规则 | 一句话 |
|---|------|--------|
| 1 | **依赖向内** | 外层（IO、框架）依赖内层（业务），内层永不知道外层存在 |
| 2 | **按业务分模块** | `auth/`、`billing/` 是一级目录；`handlers/`、`models/` 不是 |
| 3 | **端口与适配器** | 内层定义接口（端口），外层实现（适配器），在入口处装配 |
| 4 | **组装根唯一** | 只有 `apps/` 能 `new` 具体实现、读配置、连数据库 |

> [!IMPORTANT]
> 你见过的两种风格并不冲突：`core/store/api` 是**层**，`AuthHandler/AuthManager` 是**模块 × 层**的交叉点。本架构把两者统一：`modules/auth/api/handler` 就是 `AuthHandler`。

---

## 2. 顶层目录

```text
project/
├── protocol/        # 契约：proto / OpenAPI / JSON Schema / IDL + 生成代码。零依赖
├── kernel/          # 原 common：错误基类、ID、时间、Result、分页等「无业务」原语
├── modules/         # 业务模块（限界上下文），每个模块结构相同 ↓
│   ├── auth/
│   └── job/
├── platform/        # 跨模块技术设施：DB 连接池、MQ、缓存、HTTP 服务器、配置加载、遥测
├── apps/            # 可执行入口 = 组装根；一个二进制一个目录
│   ├── server/
│   ├── worker/
│   └── cli/
├── web/             # 前端独立工程（见 §7）
├── tests/           # 跨模块的 e2e / 契约测试
├── deploy/          # Dockerfile、k8s、systemd、CI
├── tools/           # 脚本、代码生成器、lint 规则
└── docs/adr/        # 架构决策记录
```

### 单个模块（每个都一样）

```text
modules/auth/
├── domain/      # 实体、值对象、领域规则、领域事件、端口接口（Repository 等）。纯逻辑，无 IO
├── app/         # 用例：编排 domain + 端口；事务边界；权限检查
├── infra/       # 出站适配器：端口的实现（DB、缓存、第三方 SDK）
├── api/         # 入站适配器：HTTP/gRPC/CLI/MQ 消费者；DTO ↔ 命令转换
└── module.*     # 模块公开面（Facade）+ 本模块的装配函数
```

---

## 3. 依赖方向

```mermaid
flowchart TD
    apps["apps (组装根)"] --> api
    apps --> infra
    apps --> platform
    api["modules/*/api"] --> app
    api --> protocol
    infra["modules/*/infra"] --> domain
    infra --> platform
    app["modules/*/app"] --> domain
    domain["modules/*/domain"] --> kernel
    platform --> kernel
    protocol
    web["web (独立)"] -. 生成的客户端 .-> protocol
```

| 层 | 可以依赖 | 禁止依赖 |
|----|----------|----------|
| `kernel` | 标准库 | 一切业务、框架 |
| `protocol` | 无（仅生成器运行时） | 一切 |
| `domain` | `kernel` | 框架、DB、HTTP、`app`、`infra`、`api` |
| `app` | `domain`、`kernel` | `infra`、`api`、具体框架 |
| `infra` | `domain`、`platform`、`kernel` | `api`、其他模块的 `infra` |
| `api` | `app`、`protocol`、`kernel` | `infra`、直接操作 DB |
| `platform` | `kernel`、第三方技术库 | 任何 `modules/*` |
| `apps` | 全部 | —（但只做装配，不写逻辑） |

### 模块之间

| 方式 | 何时用 | 怎么做 |
|------|--------|--------|
| 同步调用 | 需要即时结果 | 调用方在自己 `app` 里定义端口（如 `UserLookup`），由 `apps` 用对方 Facade 实现注入 |
| 异步事件 | 通知/解耦 | 发布领域事件 → `platform/bus` → 对方 `api` 层的 Consumer |
| 共享数据 | **禁止** | 每个模块独占自己的表；不跨模块 JOIN |

---

## 4. 一次请求的路径

```mermaid
sequenceDiagram
    participant C as Client
    participant H as api/LoginHandler
    participant U as app/LoginUseCase
    participant D as domain/User
    participant R as domain/UserRepository (端口)
    participant P as infra/PgUserRepository
    C->>H: HTTP JSON
    H->>H: 解析+校验 DTO → LoginCommand
    H->>U: execute(cmd)
    U->>R: find_by_email()
    R->>P: (运行时多态)
    P-->>U: User
    U->>D: user.verify_password()
    D-->>U: Ok / DomainError
    U-->>H: LoginResult
    H-->>C: 映射为 Response DTO / HTTP 状态码
```

---

## 5. 命名后缀词典

**规则：文件名 = `<业务名><角色后缀>`，后缀决定它在哪一层。**

| 后缀 | 层 | 职责 | 示例 |
|------|----|------|------|
| *(无后缀)* | domain | 实体 / 值对象 | `User`、`Email`、`Money` |
| `Policy` `Rule` `Spec` | domain | 可复用的业务规则 | `PasswordPolicy` |
| `Event` | domain | 领域事件 | `UserRegistered` |
| `Repository` `Store` | domain（接口） | 持久化端口 | `UserRepository` |
| `Port` / 能力名 | app（接口） | 对外部能力的抽象 | `Mailer`、`Clock`、`UserLookup` |
| `UseCase` / `Service` | app | 一个用例（动词） | `RegisterUser`、`LoginUseCase` |
| `Command` `Query` `Result` | app | 用例输入输出 | `LoginCommand` |
| `Handler` `Controller` | api | 同步入站适配 | `AuthHandler` |
| `Consumer` `Job` `Cron` | api | 异步入站适配 | `EmailJobConsumer` |
| `Request` `Response` `Dto` | api | 线上数据格式 | `LoginRequest` |
| `Mapper` | api / infra | 边界类型转换 | `UserRowMapper` |
| `<技术>Repository` / `Persistence` | infra | 端口实现 | `PgUserRepository`、`MemUserRepository` |
| `Client` `Gateway` | infra | 第三方调用 | `StripeGateway` |
| `Module` `Wiring` | 模块根 | 装配 | `AuthModule` |

> [!WARNING]
> **禁用词**：`Manager`、`Helper`、`Util`、`Processor`、`Common`、`Base`。它们不表达职责，是上帝类的温床。必须使用时，需能用一句不含“和”的话描述其职责。

> [!NOTE]
> `Worker` 有两种含义要分清：`apps/worker/` 是**进程**（组装根）；业务上的“任务”应是 `modules/job/`。

---

## 6. 语言映射

| 概念 | Rust | Go | C++ | Python |
|------|------|----|-----|--------|
| 模块 | workspace 下的 crate（`crates/auth`），小项目用 `mod` | `internal/auth/...` | CMake `add_library(auth)` + `namespace auth` | 包 `src/proj/auth/` |
| 层 | 子 `mod` 或拆 crate（`auth-domain`） | 子包 `auth/domain` | 子目录 + 子 target | 子包 |
| 端口 | `trait` | `interface`（**由使用方定义**） | 纯虚类 / `concept` | `typing.Protocol` |
| 可见性 | `pub(crate)` | `internal/`、小写标识 | `detail` 命名空间、不导出头文件 | `_前缀`、`__all__` |
| 依赖注入 | 泛型 / `Arc<dyn Trait>` | 构造函数参数 | 构造注入 `std::unique_ptr` | 构造函数参数 |
| 入口 | `apps/server/src/main.rs` | `cmd/server/main.go` | `apps/server/main.cpp` | `apps/server/__main__.py` |
| 错误 | 每层 `thiserror`，入口 `anyhow` | `errors.Is/As` + `%w` 包装 | `std::expected<T,E>` 或分层异常 | 分层异常基类 |
| 依赖检查 | crate 依赖由编译器强制 | `depguard` / `go-arch-lint` | `target_link_libraries(PRIVATE)` | `import-linter` |

> Go 惯例：`modules/` → `internal/`，`apps/` → `cmd/`，其余不变。

---

## 7. Web 前端（独立工程）

```text
web/
├── src/
│   ├── app/            # 入口、路由、全局 Provider、布局
│   ├── pages/          # 路由级页面：只组合 features，不写逻辑
│   ├── features/       # 按业务切，与后端 modules 一一对应
│   │   └── auth/
│   │       ├── ui/         # 组件 + 组件样式（CSS Modules / scoped）
│   │       ├── model/      # 状态、hooks、store
│   │       ├── api.ts      # 调用 shared/api 生成客户端
│   │       └── index.ts    # 公开面
│   └── shared/
│       ├── ui/         # 无业务组件库：Button、Modal、Table
│       ├── api/        # 由 protocol 生成的客户端 + fetch 封装
│       ├── lib/        # 纯函数工具
│       └── styles/     # design tokens（CSS 变量）、reset、主题
├── public/
└── tests/
```

| 规则 | 说明 |
|------|------|
| 依赖方向 | `app → pages → features → shared`，不可反向 |
| feature 隔离 | feature 之间不互相 import；需共享则下沉到 `shared` 或经事件/路由参数 |
| CSS 分层 | `tokens → shared/ui → feature/ui`；全局选择器只允许出现在 `shared/styles` |
| 契约 | 类型从 `protocol/` 生成，禁止手写后端 DTO |
| 检查 | `eslint-plugin-boundaries` 或 `dependency-cruiser` |
| 内嵌部署 | 构建产物由 `platform/http` 作为静态资源托管；后端 `api` 层只出 JSON |

---

## 8. 量化约束（防上帝类 / 长函数）

| 指标 | 软上限 | 超过意味着 |
|------|--------|------------|
| 函数行数 | 40 | 拆成具名步骤 |
| 函数参数 | 4 | 引入参数对象 / Command |
| 嵌套深度 | 3 | 早返回、提取函数 |
| 文件行数 | 400 | 职责不止一个 |
| 类型公开方法 | 7 | 拆分为多个用例 |
| 构造函数依赖 | 5 | 该类做了太多事 |
| 模块公开符号 | 尽量少 | Facade 泄露了内部 |
| 循环依赖 | **0** | CI 失败 |

**额外约束**
- `domain` 无 IO、无框架、无全局状态，可纯单元测试。
- 配置只在 `apps/` 读取，以强类型结构体注入。
- 错误在每个边界翻译：`DomainError → AppError → HTTP/退出码`。
- 每个边界有自己的类型：DB Row ≠ 领域实体 ≠ DTO。
- `kernel` 准入门槛：无业务语义，且至少被 3 个模块使用，否则退回原模块。

---

## 9. 测试布局

| 层 | 测试方式 | 依赖 |
|----|----------|------|
| domain | 纯单元测试 | 无 |
| app | 用例测试，端口用内存 fake（`MemUserRepository`） | 无 IO |
| infra | 集成测试（testcontainers / 临时 SQLite） | 真实中间件 |
| api | 契约测试，对照 `protocol/` | fake app |
| `tests/` | e2e，启动真实 `apps/*` | 全部 |

---

## 10. 规模伸缩：同一形状，不同粒度

| 规模 | 模块形态 | 示例（Rust） |
|------|----------|--------------|
| 脚本/小工具 | 一个模块 = 4 个**文件** | `auth/{domain,app,infra,api}.rs` |
| 中型 | 一个模块 = 4 个**目录** | `auth/domain/user.rs …` |
| 大型 | 一个模块 = 1~4 个**包/crate** | `crates/auth-domain …` |
| 分布式 | 一个模块 = 一个**服务** | `apps/auth-svc` 只装配 `auth` |

> [!TIP]
> 从小规模起步不会被锁死：因为依赖方向从第一天就正确，升级只是“把文件变成目录、把目录变成包”，代码本身不改。

---

## 11. 新增一个功能的清单（只增不改）

1. `protocol/` 新增 schema → 生成代码
2. `modules/<x>/` 按模板建 `domain / app / infra / api / module`
3. `web/src/features/<x>/` 新建前端切片
4. `apps/*/` 组装根注册 `XModule`、`pages/` 注册路由 ← **唯二需要“修改”的地方，且均为追加**
5. 补齐 §9 各层测试

---

## 12. 反模式速查

| 症状 | 病因 | 处方 |
|------|------|------|
| `AuthManager` 2000 行 | 一个类承担所有动词 | 每个动词一个 UseCase |
| `common/utils` 越来越大 | 无准入规则 | 执行 kernel 准入门槛 |
| Handler 里写 SQL/业务判断 | 跳层 | Handler 只做：解析 → 调用 → 映射 |
| Service 很胖、实体只有字段 | 贫血模型 | 规则移入实体 / Policy |
| 改一个字段动五层 | 各层共用同一结构体 | 每个边界独立类型 + Mapper |
| 模块 A ↔ B 循环 | 边界划错 | 改用事件，或抽出新模块 C |
| 测试必须起数据库 | domain/app 依赖了具体实现 | 依赖端口，注入 fake |
