# 通用软件架构规范（Agent 强制执行版 · v2）

> 适用域：中长期演进的业务/IO 密集型软件（Rust / Go / Python / C++，及独立 Web 前端）。
> **执行原则**：带编号规则（`D1–D4`、`N1`、`S1`、`Q1`、`W0–W6`、`X1–X6`）为硬约束，由 `tools/arch_check.py` 与钩子强制校验。遇与业务需求真实冲突时执行 **X6（停止并询问人类）**。

---

## §1 规则索引与顶层目录

| 编号 | 硬规则 | 校验工具 | 章节 |
|---|---|---|---|
| **D1** | 依赖只能向内，外层实现内层端口，组装根注入 | `arch_check.py` + 编译器 | §3 |
| **D2** | 跨模块只允许 `infra`/`api` 访问对方 `facade`；前端 `features/*` 零互访 | `arch_check.py` + 编译器 | §5、§9 |
| **D3** | `domain` 纯内存零 IO/框架/异步运行时；`app` 零具体 IO 驱动与框架 | `arch_check.py` | §2、§4 |
| **D4** | 模块依赖图必须为有向无环图（DAG），零循环 | `arch_check.py` | §5 |
| **N1** | 按后缀词典命名，使用明确职责词（不用 `Manager/Helper/Util/Common/Base`） | `arch_check.py` | §6 |
| **S1** | 单文件 ≤ 400 非空行；单函数 ≤ 40 行、参数 ≤ 4、嵌套 ≤ 3、构造依赖 ≤ 5 | `arch_check.py` + linter | §6 |
| **Q1** | 零新增检查抑制注释（同 **X2**） | `arch_check.py` | §8 |
| **W0–W6** | 按“计划 → 契约 → `domain` → `app` → `infra` → `api`/`apps` → 终检”推进 | `SKILL.md` + `Stop` 门禁 | §7 |
| **X1–X6** | 保护规则/检查器/既有测试、边界强类型、聚焦范围、遇冲突停机问人 | `PreToolUse` + `Stop` + CI | §8 |

```text
project/
├── AGENTS.md              # 常驻短规则（≤65行）
├── architecture.toml      # 守卫配置（受保护）
├── protocol/              # 外部契约单一真源：proto / OpenAPI / JSON Schema + 生成产物
├── kernel/                # 无业务语义、无 IO、且 ≥3 模块复用的原语（Error基类、分页、Clock接口）
├── modules/<biz>/         # 业务模块（Go 惯例 internal/<biz>/），每模块结构完全对称：
│   ├── domain/            # 实体、值对象、业务规则、领域事件、领域错误、端口接口（纯内存零IO）
│   ├── app/               # 单动词 UseCase、Command/Query/Result、事务编排
│   ├── infra/             # 出站适配器：端口实现（DB/缓存/第三方SDK/跨模块ACL）、Row/Mapper
│   ├── api/               # 入站适配器：HTTP/gRPC/CLI/MQ消费者、DTO校验与错误映射
│   └── module.*           # facade：极简对外出口 + 本模块内部装配函数
├── platform/              # 业务无关技术底座：DB连接池、HTTP Server壳、MQ客户端、日志追踪
├── apps/<bin>/            # 唯一组装根（Go 惯例 cmd/<bin>/）：读配置、建 platform、装配 modules
├── web/                   # 独立前端工程（见 §9）
├── tests/                 # 跨模块端到端 / 契约测试
└── tools/arch_check.py    # 架构守卫（受保护）
```

---

## §2 模块内五层职责契约（全正向标准）

### 1. `domain/` —— 业务真相与端口声明（核心充血层）
- **值对象**：构造即合法（`Email::parse`），保证类型携带合法性约束。
- **实体与聚合**：用业务方法封装状态转换与不变量（`user.record_login_failure()`），状态变更时产出不可变领域事件。
- **策略与错误**：纯计算规则放 `*Policy`；业务失败用领域错误枚举（`AccountLockedError`），只使用业务词汇。
- **端口（`ports.*`）**：声明所需外部能力接口（`UserRepository`、`PasswordHasher`、`AuthUnitOfWork`），方法签名只出现 `domain` 类型、`kernel` 与语言基础类型。

```python
# 标准正例：零 IO、零 ORM、不变量自洽、端口纯抽象
@dataclass(frozen=True)
class Email:
    value: str
    @classmethod
    def parse(cls, raw: str) -> "Email":
        norm = raw.strip().lower()
        if "@" not in norm or len(norm) > 254:
            raise InvalidEmailError(raw)
        return cls(norm)

@dataclass
class User:
    id: UserId
    email: Email
    password_hash: str
    status: UserStatus
    failed_attempts: int = 0

    def record_login_failure(self, max_attempts: int = 5) -> list[DomainEvent]:
        if self.status is UserStatus.LOCKED:
            raise AccountLockedError(self.id)
        self.failed_attempts += 1
        if self.failed_attempts >= max_attempts:
            self.status = UserStatus.LOCKED
            return [AccountLockedEvent(user_id=self.id)]
        return []
```

### 2. `app/` —— 用例编排层
- 每个业务动词建一个独立 `UseCase`（`RegisterUser`、`SuspendUser`），接收 `Command/Query`，返回 `Result`。
- 构造函数只接收 `domain/ports` 接口（含 `Clock`、`UnitOfWork`），步骤固定：**通过端口加载实体 → 调用实体方法执行规则 → 在事务内持久化与记录事件 → 返回结果**。

### 3. `infra/` —— 出站适配器层
- 实现 `domain/ports` 接口，构造时接收 `platform` 通用句柄（连接池 / HTTP 客户端 / 总线）。
- 维护独立存储/线上模型（`UserRow` / Wire Struct）+ 显式 `Mapper`（`Row ↔ Entity`）。
- 在边界捕获驱动/网络错误，翻译为 `domain` 业务错误（如唯一键冲突 → `EmailAlreadyTaken`）或脱敏的 `InfraError`。

### 4. `api/` —— 入站适配器层
- 薄三步：**解析并校验请求 DTO → 构造 `Command` 调用 `UseCase` → 将 `Result`/`DomainError` 映射为 `protocol` 响应 DTO 与协议状态码**。

### 5. `facade`（模块根文件 `mod.rs` / `module.go` / `__init__.py`）
- 仅导出对外承诺的极简公开接口（查询 Facade / 公开事件 / 装配工厂 `build_module`），保持内部五层私有。

---

## §3 依赖方向与依赖反转（D1 核心）

> **核心区别**：运行时 `app` 通过多态调用 `infra`，但代码静态 `import` 方向在 `domain ↔ infra` 处反转，具体实现由 `apps/` 在启动时注入。

```text
运行时调用方向：  api ──▶ app ──▶ (domain 端口接口) ──多态派发──▶ infra ──▶ platform
代码 import 方向： api ──▶ app ──▶ domain ◀─────────────────────── infra ──▶ platform
                                     ▲
                          依赖箭头在这里反转（DIP）
```

### 层间 `import` 允许矩阵（与 `architecture.toml` 一致，同层互访允许）

| 源层 \ 目标层 | `kernel` | `protocol` | `platform` | `domain` | `app` | `infra` | `api` | `facade` |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **`kernel`** | ✅ | — | — | — | — | — | — | — |
| **`protocol`** | — | ✅ | — | — | — | — | — | — |
| **`platform`** | ✅ | — | ✅ | — | — | — | — | — |
| **`domain`** | ✅ | — | — | ✅ | — | — | — | — |
| **`app`** | ✅ | — | — | ✅ | ✅ | — | — | — |
| **`infra`** | ✅ | ✅ | ✅ | ✅ | — | ✅ | — | —* |
| **`api`** | ✅ | ✅ | ✅ | ✅ | ✅ | — | ✅ | —* |
| **`facade` / `apps`** | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |

*\*跨模块场景仅允许本模块 `infra`/`api` import 他模块 `facade`（D2，见 §5）。*

### 四语言 DIP、物理隔离与工具链映射

| 维度 | Rust | Go | Python | C++ |
|---|---|---|---|---|
| **端口接口** | `trait Repo: Send + Sync` | `type Repo interface` | `class Repo(Protocol)` | 纯虚类 / `concept` |
| **注入方式** | 泛型 `<R: Repo>` 或 `Arc<dyn Repo>` | 构造参数 `NewUC(r domain.Repo)` | `__init__(self, r: Repo)` | 构造注入引用 / `unique_ptr` |
| **物理隔离（最硬）** | 大中型按层拆 crate（`auth-domain`…），小型 `mod` + `pub(crate)` | `internal/<mod>/internal/{domain,app,infra,api}`，编译器直接拦跨模块越权 | 包目录 + `__all__` + `import-linter` | 每层 `add_library(STATIC)` + `target_link_libraries(PRIVATE)` |
| **Linter / 复杂度** | `clippy`（`too-many-lines=40`、`too-many-arguments=4`） | `golangci-lint`（`depguard`、`funlen:40`、`nestif:3`） | `ruff`（`C901/PLR`）+ `mypy --strict` | `clang-tidy`（认知复杂度与函数长度） |
| **错误惯用法** | 业务层 `thiserror`，仅 `apps` 用 `anyhow` | 自定义错误 + `%w` 包装 + `errors.Is/As` | 分层异常基类 | `std::expected<T, E>` |

---

## §4 `infra` 与 `platform` 联动（数据库、事务与组装根）

### 职责分工
- **`platform/db`（技术底座，零业务知识）**：创建共享连接池、管理超时/日志拦截、暴露通用 `transaction()` 句柄，不认识任何业务表或实体。
- **`modules/<m>/infra`（业务适配器）**：持有注入的 `platform/db` 句柄；负责本模块专属表（加前缀如 `auth_users`）、SQL、迁移脚本、`Row ↔ Entity` 转换与驱动错误翻译。

### 跨 Repository 事务：Unit of Work 闭包模式
`app` 需要原子写入多个 Repository 时，通过 `domain` 声明的 `UnitOfWork` 端口包裹业务闭包，由 `infra` 调用 `platform/db` 管理 `begin / commit / rollback`：

```python
# domain/ports.py —— app 只见纯接口
class AuthTxScope(Protocol):
    @property
    def users(self) -> UserRepository: ...
    @property
    def outbox(self) -> OutboxRepository: ...

class AuthUnitOfWork(Protocol):
    def run(self, fn: Callable[[AuthTxScope], T]) -> T: ...

# app/register_user.py —— 清晰事务边界，零 SQL / 零框架 import
def execute(self, cmd: RegisterCmd) -> UserId:
    email = Email.parse(cmd.email)
    pw_hash = self._hasher.hash(cmd.password)
    def work(tx: AuthTxScope) -> UserId:
        if tx.users.find_by_email(email) is not None:
            raise EmailAlreadyTakenError(email)
        user, events = User.register(email=email, password_hash=pw_hash)
        tx.users.save(user)
        tx.outbox.append(events)
        return user.id
    return self._uow.run(work)

# infra/pg_uow.py —— 桥接 platform/db 事务连接
class PgAuthUnitOfWork:
    def __init__(self, pool: platform.db.Pool) -> None:
        self._pool = pool
    def run(self, fn: Callable[[AuthTxScope], T]) -> T:
        with self._pool.transaction() as conn:
            return fn(_PgTxScope(users=PgUserRepository(conn), outbox=PgOutboxRepository(conn)))
```

### 边界模型与组装根铁律
1. **三套独立模型**：`protocol`/`api`（DTO）≠ `domain`（Entity）≠ `infra`（Row/ORM），经显式 `Mapper` 双向转换。
2. **唯一组装根 `apps/`**：仅 `apps/<bin>/` 读取环境变量/配置文件并解析为强类型 Config，按 `Config → platform → modules → api → 启动/优雅停机` 装配，向下单向注入。

---

## §5 跨模块协作与零循环（D2、D4）

每个模块独占自己的数据库表，模块依赖图保持无环（DAG）。跨模块协作仅用两种方式：

1. **同步调用（防腐层 ACL）**：调用方 `A/domain/ports` 用自己的业务词汇定义窄接口（如 `CustomerDirectory.is_active`）→ `A/infra` 写薄适配器 import `B` 的 **`facade`** 并翻译类型 → `apps/` 注入。`A/domain` 与 `A/app` 中不出现 `B`。
2. **异步领域事件（优先用于写操作解耦）**：`A` 将事件经 `platform/bus` 发布 → `B/api/*Consumer` 订阅并调用 `B/app` 用例。

> 若两模块出现双向依赖，将至少一条边改为异步领域事件，或把共享业务概念抽出为独立模块 `C`。

---

## §6 命名、规模、错误翻译与 `kernel` 准入（N1、S1、D3）

### 后缀词典（文件名 = `<业务名><角色后缀>`）
- **`domain`**：实体/值对象（无后缀：`User`/`Email`）、`Policy`/`Rule`、`Event`、`Error`、`Repository`/`Store`/`UnitOfWork`、能力接口（`Clock`/`Mailer`）
- **`app`**：单动词 `UseCase`（`RegisterUser`）、`Command`/`Query`/`Result`
- **`infra`**：`<技术>Repository`（`PgUserRepository`/`MemUserRepository`）、`Gateway`/`Client`/`Adapter`、`Row`/`Mapper`
- **`api`**：`Handler`/`Controller`/`Router`、`Consumer`/`Scheduler`、`Request`/`Response`/`Dto`
- **模块根**：`Facade`/`Module`

### 模糊词正向替代（触发 `N1` 时按此改名）
- `AuthManager` → 按动词拆分为独立 `UseCase`（`LoginUser`、`RefreshToken`）
- `*Helper` / `*Util` → 纯规则放 `domain/*Policy`、转换放 `*Mapper`、通用原语放 `kernel/<具名概念>`
- `BaseService` → 用组合 + 端口接口 + 装饰器替代继承

### 规模上限与错误翻译
- **量化上限（S1）**：单文件 ≤ 400 非空行、单函数 ≤ 40 行、参数 ≤ 4（超出改用 `Command`/`Options`）、嵌套 ≤ 3（早返回）、公开方法 ≤ 7、构造依赖 ≤ 5、循环依赖 = 0。
- **分层错误翻译**：`infra`（捕获驱动错 → 翻译为 `DomainError` 或脱敏 `InfraError`）→ `app`（透传或补用例错）→ `api`（`ErrorMapper` 映射协议状态码，对外隐藏堆栈与 SQL）。
- **`kernel` 三条准入**：无业务语义 + 零外部 IO 依赖 + 已被 ≥ 3 个独立模块复用。`protocol` 为跨进程契约单一真源，生成产物不手改。

---

## §7 分步执行协议与测试规范（W0–W6）

新增功能或跨层修改按**由内而外**顺序推进；单文件同层小改动可直接修改并过 W6 门禁：

| 阶段 | 交付物 | 测试策略 | 退出门禁 |
|---|---|---|---|
| **W0 计划** | 读现存 `facade`/`ports`/`apps`；列模块、端口签名与文件清单 | — | 清单符合命名与依赖方向 |
| **W1 契约** | 更新 `protocol/` 并重新生成代码（无契约变更跳过） | Schema 校验 | 生成产物干净 |
| **W2 领域** | `domain/` 实体、值对象、规则、错误、端口接口 | **测试先行**：写不变量与边界纯单测（零 IO） | `domain` 单测绿 + `arch_check --changed` 过 |
| **W3 应用** | `app/` 单动词 `UseCase` + 内存 Fake 端口 | **测试先行**：用内存 Fake 覆盖成功/拒绝/异常/回滚 | `domain+app` 全绿 + `arch_check --changed` 过 |
| **W4 设施** | `infra/` 端口实现、`Mapper`、错误翻译、SQL | **成对交付**：临时库 / 容器 / 录制 fixture 集成测试 | 集成测试绿 + `arch_check --changed` 过 |
| **W5 入口** | `api/` 校验与映射、`facade`、`apps/` 接线（及 `web/`） | **契约/e2e 测试**：验证状态码、序列化与鉴权 | 契约/e2e 测试绿 |
| **W6 终检** | 全量校验 + `git status` 复核 | 全量既有 + 新增测试 | `arch_check.py` + linter + 测试全为 0 |

- **修 Bug 铁律**：先写能稳定复现的失败测试，再修复变绿。
- **替身原则**：`app` 测试优先用可复用内存 Fake（如 `MemUserRepository`），并让 Fake 与真实实现共用同一套**端口一致性测试套件**，避免脆弱行为 Mock。

---

## §8 Agent 反作弊红线（X1–X6）

| 编号 | 红线要求 | 唯一正确动作 |
|---|---|---|
| **X1** | 保持裁判不可篡改（规则、守卫、linter 配置、CI、已提交测试只读） | 修复自身实现代码；确需改动受保护文件走 **X6** |
| **X2 (Q1)** | 零抑制注释（不加 `#[allow]`、`//nolint`、`# noqa`、`# type: ignore`、`eslint-disable`、`@ts-ignore`） | 解决根因（拆函数、补类型、改分层） |
| **X3** | 边界全程强类型 | 定义显式 `Command`/`Result`/`DTO`/`Row`，不用 `Any`/`interface{}`/`void*` 绕类型 |
| **X4** | 真实完整实现与断言 | 写完逻辑并保留全部断言；遇阻塞如实汇报 |
| **X5** | 聚焦任务范围、保持单责 | 新动词建新 `UseCase`，不顺手重构无关模块 |
| **X6** | 规则与需求真实冲突时立刻停机 | 列出冲突规则编号、原因与 2 个权衡方案，交由人类裁决并记录 ADR |

---

## §9 规模伸缩与 Web 前端（独立工程）

- **规模演进**：同一依赖方向可无缝从“一层 1 文件”→“一层 1 目录”→“一层 1 crate/静态库”→“单模块独立服务”。存量旧仓库可先将 `architecture.toml` 的 `suppressions.level = "warn"` 并对 PR 跑 `arch_check.py --changed origin/main` 渐进收敛。
- **Web 前端（`web/src/`）**：
  - 目录：`app/`（入口/路由/Provider）→ `pages/`（仅拼装 features）→ `features/<biz>/{api.ts,model/,ui/,index.ts}` → `shared/{api/,ui/,lib/,styles/}`。
  - 单向依赖：`web_app → web_pages → web_feature → web_shared`（D1）。
  - `features/*` 之间零横向 import（D2），联动由 `pages/` 组合或经路由/`shared` 事件总线传递。
  - 类型从 `protocol/` 生成到 `shared/api/`；全局 CSS 变量（Design Tokens）仅放 `shared/styles/`，组件使用局部作用域样式。
