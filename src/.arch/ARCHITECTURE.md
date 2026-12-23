# 模块化软件架构规范（v2）

> 适用域：中长期演进的业务/IO 密集型软件（Rust / Go / Python / C++，及独立 Web 前端）。
> 本文定义设计要求。项目配置 `.arch/config.toml` 只写差异，未指定的设置继承 `.arch/defaults.toml` 与所选语言布局。执行流程只在根目录 `AGENTS.md` 维护。下表区分默认自动检查、可选工具和人工评审。

---

## §1 规则索引与顶层目录

| 规则（兼容编号） | 设计要求 | 随附工具实际检查范围 | 章节 |
|---|---|---|---|
| `Depend.Layer`（D1） | 静态依赖向内，组装根注入实现 | 校验已归类代码之间可解析的引用，装配职责需评审 | §3 |
| `Depend.CrossModule`（D2） | 跨模块只访问公开面，前端功能彼此隔离 | 校验已识别的跨模块引用，数据表归属需评审 | §5、§9 |
| `Depend.ForbiddenImport`（D3） | 领域无 IO、框架与异步运行时，用例层无具体 IO 驱动与框架 | 匹配禁用库前缀，无法证明运行时没有 IO | §2、§4 |
| `Depend.Cycle`（D4） | 模块依赖无环 | 全量扫描已解析的跨模块边，增量和解释模式跳过 | §5 |
| `Naming`（N1） | 名称体现职责 | 仅匹配配置中的文件名及类型名禁用模式 | §6 |
| `Size`（S1） | 控制文件、函数与类型规模 | 默认检查文件非空行数，可选函数、参数、嵌套和公开方法检查 | §6 |
| `Suppression`（Q1） | 不添加检查抑制注释 | 在扫描到的非测试文件中逐行匹配文本，含历史行和字符串 | §8 |
| `Feature.Atomic` | 每项只交付一个可独立验收的行为 | 校验清单中的名称与验收条件，粒度需评审 | §7 |
| `Depend.TaskOrder` | 任务依赖无环，按拓扑序实施 | 校验所列前置任务、环和验收状态 | §7 |
| `Task.TestFirst` | 新增或改变行为、修 Bug 必须执行 TDD | 校验清单中的失败与通过记录，实际执行顺序需评审 | §7 |
| 交付约束 | 保护配置与测试、保证交付质量 | 钩子覆盖部分受保护路径，其他要求靠 Agent 执行与评审 | §8 |

默认检查器基于路径模式和静态文本解析。未归类文件仅适用相应文本规则，未解析的引用不进入依赖图。
用 `python .arch/arch_check.py --explain <项目相对路径>` 核查分类与引用。解释模式只供诊断。
Stop 固定先运行 `python .arch/arch_check.py` 做全量架构检查，再按顺序运行 `[gate].commands` 的附加命令。默认 `commands = []`，仅检查架构和已有的 `arch-tasks.toml`。`[protection]` 控制额外保护路径和已提交测试。钩子无法验证开发顺序、测试先行或是否完整阅读规范。

```text
project/
├── AGENTS.md              # 完整规范入口与执行流程
├── arch-tasks.toml        # 多行为开发时按需创建，项目自行维护
├── .arch/                 # 本规范、守卫、配置及钩子实现
├── protocol/              # 外部契约单一真源：proto / OpenAPI / JSON Schema + 生成产物
├── kernel/                # 无业务语义、无 IO、且 ≥3 模块复用的原语（Error基类、分页、Clock接口）
├── modules/<biz>/         # 业务模块（Go 惯例 internal/<biz>/），每模块结构完全对称：
│   ├── domain/            # 实体、值对象、业务规则、领域事件、领域错误、端口接口（纯内存零IO）
│   ├── usecases/          # 单动词 UseCase、Command/Query/Result、事务编排
│   ├── infra/             # 出站适配器：端口实现（DB/缓存/第三方SDK/跨模块ACL）、Row/Mapper
│   ├── api/               # 入站适配器：HTTP/gRPC/CLI/MQ消费者、DTO校验与错误映射
│   └── module.*           # facade：极简对外出口 + 本模块内部装配函数
├── platform/              # 业务无关技术底座：DB连接池、HTTP Server壳、MQ客户端、日志追踪
├── apps/<bin>/            # 唯一组装根（Go 惯例 cmd/<bin>/）：读配置、建 platform、装配 modules
├── web/                   # 独立前端工程（见 §9）
└── tests/                 # 跨模块端到端 / 契约测试
```

---

## §2 模块内五层职责契约

### 1. `domain/` —— 业务真相与端口声明（核心充血层）
- **值对象**：构造即合法（`Email::parse`），保证类型携带合法性约束。
- **实体与聚合**：用业务方法封装状态转换与不变量（`user.record_login_failure()`），状态变更时产出不可变领域事件。
- **策略与错误**：纯计算规则放 `*Policy`；业务失败用领域错误枚举（`AccountLockedError`），只使用业务词汇。
- **端口（`ports.*`）**：声明所需外部能力接口（`UserRepository`、`PasswordHasher`、`AuthUnitOfWork`），方法签名只出现 `domain` 类型、`kernel` 与语言基础类型。用例编排仍归 `usecases`，由 `infra` 实现端口并翻译外部类型。

```python
# 标准正例：零 IO、零 ORM、不变量自洽、端口纯抽象
@dataclass(frozen=True)
class Email:
    value: str
    def __post_init__(self) -> None:
        if "@" not in self.value or len(self.value) > 254:
            raise InvalidEmailError(self.value)

    @classmethod
    def parse(cls, raw: str) -> "Email":
        return cls(raw.strip().lower())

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

### 2. `usecases/` —— 用例编排层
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

## §3 依赖方向与依赖反转

> **核心区别**：运行时 `usecases` 通过多态调用 `infra`，但代码静态 `import` 方向在 `domain ↔ infra` 处反转，具体实现由 `apps/` 在启动时注入。

```text
运行时调用方向：  api ──▶ usecases ──▶ (domain 端口接口) ──多态派发──▶ infra ──▶ platform
代码 import 方向： api ──▶ usecases ──▶ domain ◀─────────────────────── infra ──▶ platform
                                          ▲
                               依赖箭头在这里反转（DIP）
```

### 层间 `import` 允许矩阵（默认配置，同层互访允许，项目可覆盖 `[allow]`）

| 源层 \ 目标层 | `kernel` | `protocol` | `platform` | `domain` | `usecases` | `infra` | `api` | `facade` |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **`kernel`** | ✅ | — | — | — | — | — | — | — |
| **`protocol`** | — | ✅ | — | — | — | — | — | — |
| **`platform`** | ✅ | — | ✅ | — | — | — | — | — |
| **`domain`** | ✅ | — | — | ✅ | — | — | — | — |
| **`usecases`** | ✅ | — | — | ✅ | ✅ | — | — | — |
| **`infra`** | ✅ | ✅ | ✅ | ✅ | — | ✅ | — | —* |
| **`api`** | ✅ | ✅ | ✅ | ✅ | ✅ | — | ✅ | —* |
| **`facade` / `apps`** | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |

*\*跨模块场景仅允许本模块 `infra`/`api` import 他模块 `facade`（`Depend.CrossModule`，见 §5）。*

### 四语言 DIP、物理隔离与工具链建议

以下为项目可选的组织和工具配置，安装器不生成编译目标、语言 linter 或 CI 配置。

| 维度 | Rust | Go | Python | C++ |
|---|---|---|---|---|
| **端口接口** | `trait Repo: Send + Sync` | `type Repo interface` | `class Repo(Protocol)` | 纯虚类 / `concept` |
| **注入方式** | 泛型 `<R: Repo>` 或 `Arc<dyn Repo>` | 构造参数 `NewUC(r domain.Repo)` | `__init__(self, r: Repo)` | 构造注入引用 / `unique_ptr` |
| **包边界** | 大中型按层拆 crate（`auth-domain`…），小型 `mod` + `pub(crate)` | `internal/<mod>/internal/{domain,usecases,infra,api}`，编译器直接拦跨模块越权 | 包目录 + `__all__` + `import-linter` | 每层 `add_library(STATIC)` + `target_link_libraries(PRIVATE)` |
| **Linter / 复杂度** | `clippy`（`too-many-lines=40`、`too-many-arguments=4`） | `golangci-lint`（`depguard`、`funlen:40`、`nestif:3`） | `ruff`（`C901/PLR`）+ `mypy --strict` | `clang-tidy`（认知复杂度与函数长度） |
| **错误惯用法** | 业务层 `thiserror`，仅 `apps` 用 `anyhow` | 自定义错误 + `%w` 包装 + `errors.Is/As` | 分层异常基类 | `std::expected<T, E>` |

---

## §4 `infra` 与 `platform` 联动（数据库、事务与组装根）

### 职责分工
- **`platform/db`（技术底座，零业务知识）**：创建共享连接池、管理超时/日志拦截、暴露通用 `transaction()` 句柄，不认识任何业务表或实体。
- **`modules/<m>/infra`（业务适配器）**：持有注入的 `platform/db` 句柄；负责本模块专属表（加前缀如 `auth_users`）、SQL、迁移脚本、`Row ↔ Entity` 转换与驱动错误翻译。

### 跨 Repository 事务：Unit of Work 闭包模式
`usecases` 需要原子写入多个 Repository 时，通过 `domain` 声明的 `UnitOfWork` 端口包裹业务闭包，由 `infra` 调用 `platform/db` 管理 `begin / commit / rollback`：

```python
# domain/ports.py —— usecases 只见纯接口
class AuthTxScope(Protocol):
    @property
    def users(self) -> UserRepository: ...
    @property
    def outbox(self) -> OutboxRepository: ...

class AuthUnitOfWork(Protocol):
    def run(self, fn: Callable[[AuthTxScope], T]) -> T: ...

# usecases/register_user.py —— 清晰事务边界，零 SQL / 零框架 import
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

## §5 跨模块协作与零循环（`Depend.CrossModule`、`Depend.Cycle`）

每个模块独占自己的数据库表，模块依赖图保持无环（DAG）。跨模块协作仅用两种方式：

1. **同步调用（防腐层 ACL）**：调用方 `A/domain/ports` 用自己的业务词汇定义窄接口（如 `CustomerDirectory.is_active`）→ `A/infra` 写薄适配器 import `B` 的 **`facade`** 并翻译类型 → `apps/` 注入。`A/domain` 与 `A/usecases` 中不出现 `B`。
2. **异步领域事件（优先用于写操作解耦）**：`A` 将事件经 `platform/bus` 发布 → `B/api/*Consumer` 订阅并调用 `B/usecases` 用例。

> 若两模块出现双向依赖，将至少一条边改为异步领域事件，或把共享业务概念抽出为独立模块 `C`。

---

## §6 命名、规模、错误翻译与 `kernel` 准入

### 后缀词典（文件名 = `<业务名><角色后缀>`）
- **`domain`**：实体/值对象（无后缀：`User`/`Email`）、`Policy`/`Rule`、`Event`、`Error`、`Repository`/`Store`/`UnitOfWork`、能力接口（`Clock`/`Mailer`）
- **`usecases`**：单动词 `UseCase`（`RegisterUser`）、`Command`/`Query`/`Result`
- **`infra`**：`<技术>Repository`（`PgUserRepository`/`MemUserRepository`）、`Gateway`/`Client`/`Adapter`、`Row`/`Mapper`
- **`api`**：`Handler`/`Controller`/`Router`、`Consumer`/`Scheduler`、`Request`/`Response`/`Dto`
- **模块根**：`Facade`/`Module`

### 模糊词正向替代（触发 `Naming` 时按此改名）
- `AuthManager` → 按动词拆分为独立 `UseCase`（`LoginUser`、`RefreshToken`）
- `*Helper` / `*Util` → 纯规则放 `domain/*Policy`、转换放 `*Mapper`、通用原语放 `kernel/<具名概念>`
- `BaseService` → 用组合 + 端口接口 + 装饰器替代继承

### 规模上限与错误翻译
- **默认设计目标（`Size`）**：单文件 ≤ 400 非空行、单函数 ≤ 40 行、参数 ≤ 4（超出改用 `Command`/`Options`）、嵌套 ≤ 3（早返回）、公开方法 ≤ 7、构造依赖 ≤ 5、循环依赖 = 0。
- **实际检查**由 `[limits]` 与 `[rules]` 控制。默认只启用 `file_lines = 400`。`function_lines`、`parameters`、`nesting`、`public_methods` 默认均为 `-1`（关闭），分别用正整数启用。Python 使用语法树，其余语言根据常见声明和花括号估算，构造依赖数由评审确认。
- **分层错误翻译**：`infra`（捕获驱动错 → 翻译为 `DomainError` 或脱敏 `InfraError`）→ `usecases`（透传或补用例错）→ `api`（`ErrorMapper` 映射协议状态码，对外隐藏堆栈与 SQL）。
- **`kernel` 三条准入**：无业务语义 + 零外部 IO 依赖 + 已被 ≥ 3 个独立模块复用。`protocol` 为跨进程契约单一真源，生成产物不手改。

---

## §7 功能验收与测试契约

**功能原子化、依赖拓扑序和测试驱动开发（TDD）是强制开发规范。** 执行步骤和变更处理见根目录 `AGENTS.md`。任务依赖描述验收前提，与代码的静态引用方向分别检查。

- 每项要有能判断成败的预期结果。前置任务通过后才能开始下游。单项独立改动可省清单，仍须验证。
- 先用失败测试证明行为差距，再以最小改动通过测试，重构后复跑。修 Bug 保留复现测试。纯重构用改动前后均通过的行为测试验证。

- 领域测试覆盖构造约束、状态转换与拒绝分支，全部在内存中运行。
- 用例测试优先用可复用的内存 Fake。让 Fake 与真实实现共用端口一致性测试，核对错误语义与回滚行为。
- 设施测试使用临时数据库、容器或录制的 fixture，验证查询、写入、类型转换与驱动错误映射。
- 接口契约测试覆盖序列化、鉴权、状态码与错误响应。端到端测试从真实入口验证装配。

---

## §8 Agent 交付约束

文件编辑钩子按工具与路径匹配。Stop 在 Git 可用且有 HEAD 时核对受保护文件及已提交测试相对 HEAD 的改动，无法区分用户已有改动和本轮改动。保留用户原有工作。重试次数有上限，钩子放行不代表所有要求已满足。

| 规则 | 红线要求 | 处理方式 |
|---|---|---|
| **ProtectRules** | 保持裁判不可篡改（规则、守卫、linter 配置、CI、已提交测试只读） | 先修正实现。确需修改受保护文件时按 **ResolveConflict** 处理 |
| **Suppression** | 零抑制注释（不加 `#[allow]`、`//nolint`、`# noqa`、`# type: ignore`、`eslint-disable`、`@ts-ignore`） | 解决根因（拆函数、补类型、改分层） |
| **TypedBoundary** | 边界全程强类型 | 定义显式 `Command`/`Result`/`DTO`/`Row`，不用 `Any`/`interface{}`/`void*` 绕类型 |
| **CompleteImplementation** | 真实完整实现与断言 | 写完逻辑并保留全部断言，遇阻塞如实汇报 |
| **TaskScope** | 聚焦任务范围、保持单责 | 新动词建新 `UseCase`，不顺手重构无关模块 |
| **ResolveConflict** | 规则与需求真实冲突时立刻停机 | 列出冲突规则名称、原因与 2 个权衡方案，交由人类裁决并记录 ADR |

---

## §9 规模伸缩与 Web 前端（独立工程）

- **规模演进**：保持依赖方向，按需将层从单文件拆为目录、包或服务。目录变动、拆 crate 或拆服务时，同步核对 `.arch/config.toml` 的语言选择、层路径、导入解析与模块标识。
- **存量项目**：可先将 `[rules]` 下的 `suppressions` 设为 `"warn"`，仅影响 `Suppression`。增量命令按变更文件检查，不能代替全量循环检测。
- **Web 前端（`web/src/`）**：
  - 目录：`app/`（入口/路由/Provider）→ `pages/`（仅拼装 features）→ `features/<biz>/{api.ts,model/,ui/,index.ts}` → `shared/{api/,ui/,lib/,styles/}`。
  - 单向依赖：`web_app → web_pages → web_feature → web_shared`（`Depend.Layer`）。
  - `features/*` 之间零横向 import（`Depend.CrossModule`），联动由 `pages/` 组合或经路由/`shared` 事件总线传递。
  - 类型从 `protocol/` 生成到 `shared/api/`；全局 CSS 变量（Design Tokens）仅放 `shared/styles/`，组件使用局部作用域样式。
