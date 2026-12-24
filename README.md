# Arch-Guard

Arch-Guard 为开发者和 AI 编程助手提供一套模块化单体架构，帮助团队确定**新功能放在哪里、模块之间如何协作、怎样发现越界依赖**。它适合包含业务规则、数据库或外部服务的应用，也支持独立 Web 前端。

- **[架构规范](src/.arch/ARCHITECTURE.md)** 约定如何按业务拆模块，如何在模块内分开业务规则、用例、外部实现和请求入口，并给出依赖矩阵、命名和测试约定。
- **静态检查器** 检查层间依赖、跨模块访问、禁用库、循环依赖、命名和代码规模，也会报告可能让工具跳过检查的注释或代码属性。支持 Rust、Go、Python、C/C++ 和 JavaScript/TypeScript。
- **[开发流程](src/AGENTS.md)** 强制按可验收行为拆分功能，按依赖拓扑序实施，逐项执行测试驱动开发（TDD）。Antigravity、Codex 和 Claude Code 共用这套流程和检查器。
- **[UML 驱动开发](src/.arch/UML.md)** 可选。AI 在编码前画用例图、组件图、类图和时序图，锁定模块目录和类型文件。实现后由程序对照结构，独立子智能体复核行为。

## 让 AI 先设计再实现

```sh
python install.py init ../my-project --language rust --uml
```

只需 Python 3.11+ 标准库。空项目从第一个业务需求开始建图。AI 读到安装后的 `AGENTS.md` 时，会得到以下流程。项目自己维护 `architecture/` 下的 PlantUML 文件，升级保留。已有项目也可运行 `upgrade ../my-project --uml`。已有 `architecture/components.puml` 时会自动启用，接入前请对照[语法和 Rust 示例](src/.arch/UML.md)。

| 时机 | AI 执行的命令 | 作用 |
|---|---|---|
| 新需求 | `python .arch/arch_check.py --design` | 检查四种图和跨图引用，允许代码尚未创建 |
| 设计完成 | `python .arch/arch_check.py --lock-design` | 锁定设计，开始按图执行 TDD |
| 维护已有功能 | `python .arch/arch_check.py --impact Store` | 查找相关类、文件和用例。也接受设计 ID 和路径 |
| 维护者确认设计变更 | `python .arch/arch_check.py --revise-design` | 只改受影响的图，重新校验锁定后再实现 |
| 测试通过后 | `python .arch/arch_check.py --review` | 全量检查并核对本地独立审查回执。缺少回执时给出派发指令 |

程序核查已归类源码、声明的成员、接口和跨模块静态依赖。Python 使用 AST，其他语言匹配常见声明。关键时序和异常分支由测试和只读子智能体验证。Stop 提醒主线程派发审查，审查子智能体通过客户端事件回传结论。代码、测试源码、UML 或任务清单变动后旧回执失效。普通全量检查不要求回执。客户端未启用钩子、不能派发或重试耗尽时，不能据此认定独立审查已通过。

## 样板项目

下面以带登录功能的 Python 项目为例，采用[架构规范](src/.arch/ARCHITECTURE.md) §1 的通用目录和 §9 的前端布局。业务目录按需创建，安装器只写入 Arch-Guard 套件和客户端入口。

```text
my-project/
├── AGENTS.md
├── .arch/
├── protocol/
│   └── openapi.yaml
├── kernel/
├── modules/
│   └── auth/
│       ├── domain/
│       │   ├── user.py
│       │   └── ports.py
│       ├── usecases/
│       │   └── login_user.py
│       ├── infra/
│       │   └── sqlite_user_repository.py
│       ├── api/
│       │   └── login_handler.py
│       └── __init__.py
├── platform/
│   └── db/
├── apps/
│   └── server/
│       └── main.py
├── web/
│   └── src/
│       ├── app/
│       ├── pages/
│       ├── features/
│       │   └── auth/
│       └── shared/
└── tests/
    └── test_login.py
```

### 功能示例 · 登录失败五次后锁定账户

1. 前端的 `features/auth/` 提交登录表单。`api/login_handler.py` **校验请求**，构造登录命令并交给 `usecases/login_user.py`。
2. `LoginUser` 通过 `domain/ports.py` 声明的接口**加载用户并验证密码**。验证失败时，调用 `User.record_login_failure()`。
3. `domain/user.py` 中的 `User` 累加失败次数。达到五次时，**锁定账户**，并产生 `AccountLockedEvent`。
4. 用例通过仓储接口**保存用户状态**，由 `infra/sqlite_user_repository.py` 写入 SQLite。`api` 将用例结果映射为 HTTP 响应。

把 SQLite 换成 PostgreSQL，主要改动集中在 `infra/` 的仓储实现、`platform/db/` 的连接管理和 `apps/server/` 的装配代码。

如果在 `domain/user.py` 第一行直接写入 `import sqlite3`，Arch-Guard 会指出违规位置和规则名称。诊断首行保留旧编号，兼容已有脚本。

```text
modules/auth/domain/user.py:1: error[D3] domain 层禁止使用 `sqlite3`
    Depend.ForbiddenImport · 把 IO 或框架调用移到适配器，通过 domain/ports 访问外部能力（§2、§4）。
```

## 怎样拆分和验收功能

**每个任务交付一个能单独验证的行为。** “记录登录失败”和“第五次失败后锁定”各有验收条件。建表、写 SQL 和接入路由属于实现步骤。任务和测试用行为命名，避免单字母编号。

单个独立行为直接做，简要报告验收和测试结果。多个行为在项目根目录共用一个 `arch-tasks.toml`，由项目按需创建，安装和升级均不会改写。下面的示例中，第一项已经验收，第二项刚就绪。

```toml
[FeatureCountFailures]
accept = "密码错误时，失败次数加一"
red = "test_failed_login 预期 1，实际 0"
green = "test_failed_login 和登录回归通过"

[FeatureLockAccount]
depends_on = ["FeatureCountFailures"]
accept = "第四次失败仍可登录，第五次失败后锁定"
```

运行 `python .arch/arch_check.py --tasks` 按拓扑序查看清单。只列直接前置，先做就绪任务。先运行测试并确认失败原因，再填 `red`。最小实现通过后按需重构，复跑相关测试和增量检查，通过后填 `green`，再做下游任务。

| 遇到变化 | 怎样处理 |
|---|---|
| 锁定阈值从五次改为三次 | 未完成时更新验收条件。已验收时新增 `TaskChangeLockThreshold`，先验证第二次与第三次的边界，再改规则并回归相关下游。若与受保护的旧断言冲突，按规范 §8 处理。 |
| 补一个边界场景 | 在当前行为下加测试。改一行逻辑也执行 TDD。纯重构复跑原行为测试，纯文案或样式改动直接核对效果。 |
| 修复登录成功后计数未清零 | 先用回归测试复现，再修复并保留测试。单个独立 Bug 无需另建清单。 |

增量和全量检查都会校验已有清单，拒绝缺失前置、依赖环、提前开始下游和缺少 `red` 的通过记录。增量允许进行中的任务，全量与 Stop 拒绝只有 `red` 的任务。尚未开始的任务可以保留。检查器只核对声明，无法推断遗漏的任务、验证测试质量或证明实际执行顺序。项目测试可加入 `[gate].commands`。

## 如何开始

需要 Python 3.11+，仅使用标准库。请确保客户端运行钩子时能通过 `python` 找到该解释器。增量检查和识别已提交的受保护文件需要 Git。

### 1. 安装到目标项目

在 Arch-Guard 源码目录运行[安装器](install.py)。以下命令假设样板项目位于同级目录 `my-project/`。

```sh
python install.py init ../my-project --language=python
```

省略 `--language` 时使用通用布局。首次安装默认接入 Antigravity、Codex 和 Claude Code。只接入部分客户端时，可在命令末尾追加 `--agent codex --agent claude` 等选项。重复安装可追加客户端，安装器不会复制源仓库的 `.git`。

### 2. 验证检查范围

进入目标项目，先用 `--explain` 核对一个真实文件的归属，再运行全量检查。使用其他项目时，将示例路径换成自己的业务文件。

```sh
cd ../my-project
python .arch/arch_check.py --explain modules/auth/domain/user.py
python .arch/arch_check.py
```

样板中的 `user.py` 应显示 `层=domain 模块=modules/auth`。若显示“未归类”，请先核对 `.arch/config.toml` 的 `[project]`，特殊布局可覆盖 `[[layers]]` 和 `[resolve]`。**未归类文件会跳过依赖检查**，全量通过也不能说明覆盖了全部业务代码。

- **增量检查**用 `python .arch/arch_check.py --changed HEAD`，检查变更的源码和已有任务清单，跳过模块环检测。Git 或基准不可用时回退到全量源码扫描。
- **退出码**为 `0` 通过、`1` 违规、`2` 配置或参数错误。`--explain` 仅供诊断。
- **启用钩子前**请检查脚本和命令，按客户端要求信任项目和钩子。Codex 可用 `/hooks` 查看。钩子有重试上限，需要强制合并检查时请在 CI 独立运行全量命令。

### 3. 按需修改 `.arch/config.toml`

初始化生成[带注释的配置](src/.arch/config.toml)，只启用 `[project].language`。其余选项的注释显示初始化时该语言的实际默认值。例如，Rust 项目会显示 `# modules = "crates"`。只需去掉节名和要修改的选项前的 `#`，保存后下次检查即生效。

每次运行按 **[内置默认值](src/.arch/defaults.toml) → 语言布局 → 项目覆盖** 读取。删除覆盖项即可恢复当前默认值。升级保留已有的 `config.toml`，升级或手动切换语言后，原有注释不会自动刷新。

| `--language` 或 `[project].language` | 额外识别的布局 |
|---|---|
| `generic`（默认） | 通用规则覆盖 `modules/`、`internal/`、`apps/`、`cmd/`、`web/src/` 等路径 |
| `rust` | `crates/auth/src/domain/`、`crates/auth-domain/src/`，按业务名合并分层 crate |
| `python` | `src/<包>/<模块>/domain/` |
| `go` | `internal/<模块>/internal/domain/`、`cmd/`，通用规则也支持 |
| `cpp` | `src/<模块>/domain/` |
| `typescript`、`javascript`、`web` | 独立前端的 `src/{app,pages,features,shared}`，`@/` 指向 `src/` |

语言选择用于补充布局，所有支持的源码后缀仍参与扫描。切换语言直接修改 `[project].language`。混合项目可用 `modules`、`apps`、`web` 指定各自的目录。

如果接入的是 Rust 项目，可以将文件上限改为 500 行、命名问题改为警告，并在架构检查后追加 Rust 测试。

```toml
[project]
language = "rust"

[limits]
file_lines = 500

[rules]
naming = "warn"

[gate]
commands = [["cargo", "test"]]
```

- 表按键合并，列表整体替换。`[[layers]]` 按 `name` 匹配，只替换所列层的路径。`[scan].exclude` 为额外排除项，保留内置构建目录排除规则。
- 七类规则分别支持 `error`、`warn`、`off`，默认均为 `error`。文件上限默认为 400 非空行。函数行数、参数数量、嵌套深度和公开方法数默认均为 `-1`（关闭），填写正整数即可单独启用。旧配置的 `0` 仍按关闭处理。
- Stop 固定先运行 `python .arch/arch_check.py` 做全量架构检查。`[gate]` 下的 `commands = []` 表示没有附加命令。上例的 `cargo test` 仅运行 Rust 测试，默认不检查架构。附加命令在项目根目录按顺序执行，与架构检查共享 `timeout`（默认 540 秒）。
- `[protection]` 管理受保护路径和已提交测试。
- 用 `python .arch/arch_check.py --config candidate.toml` 临时替代项目覆盖文件，仍继承内置规则。配置错误会指出问题并退出。

维护者可以直接编辑 `config.toml`。默认保护范围包括此文件，Stop 会报告它相对 HEAD 的变更。请在审核设置后单独提交，再启动 Agent 开发任务。

### 安装器写入的文件

```text
my-project/
├── AGENTS.md                 # 每项任务先通读完整规范，含修 Bug。开发流程只维护在这里
├── CLAUDE.md                 # Claude Code 导入 @AGENTS.md
├── .arch/
│   ├── ARCHITECTURE.md       # 完整规范
│   ├── arch_check.py         # 静态检查器
│   ├── task_plan.py          # 任务依赖与测试记录检查
│   ├── config.toml           # 只写项目差异，升级保留
│   ├── defaults.toml         # 版本自带的规则与语言布局
│   ├── arch_config.py        # 守卫和钩子共用的配置加载器
│   ├── metrics.py            # 可选规模检查
│   ├── hooks/                # 共享检查逻辑与各客户端适配器
│   └── manifest.json         # 版本、启用的客户端、受管文件
├── .agents/                  # Antigravity 钩子，Antigravity 与 Codex 共用的技能
├── .claude/                  # Claude Code 钩子与技能
└── .codex/                   # Codex 钩子
```

### 升级与旧配置迁移

回到 Arch-Guard 源码目录运行升级命令。升级沿用已经启用的客户端。

```sh
python install.py upgrade ../my-project
```

首次升级时，若没有 `config.toml`，安装器将旧 `architecture.toml` 和 `gate.json` 中的差异迁入新配置，旧文件保留作备份，运行时不再读取。架构检查固定先运行一次，原有附加命令继续执行。升级后请复核自定义层路径和命令。

安装器更新规范、检查器、钩子及受管技能。请将团队指令写在 `AGENTS.md` 的受管区块之外。`CLAUDE.md` 的原有内容保留。客户端钩子沿用各自要求的 JSON 格式，`manifest.json` 仅记录安装状态。

## 目录职责

表中的 `<业务>` 对应上例的 `auth`。新增订单、支付等模块时，沿用相同的内部分层。

| 目录或文件 | 预期职责 | 典型内容 |
|---|---|---|
| `AGENTS.md` | 引导助手先读完整规范，约定开发和验证流程 | 每项任务的执行步骤 |
| `.arch/` | 集中存放规范、检查器、项目配置和钩子实现 | `ARCHITECTURE.md`、`config.toml` |
| `protocol/` | 统一管理跨进程契约和生成产物 | OpenAPI、Protobuf、JSON Schema |
| `kernel/` | 存放无业务语义、无 IO、至少三个模块共用的原语 | 分页类型、时钟接口 |
| `modules/<业务>/` | 封装一项业务及其数据，独立维护自己的表 | `auth/`、`order/` |
| ↳ `domain/` | 定义实体、值对象、业务规则、事件和所需的外部能力接口（端口） | `User`、`Email`、`UserRepository` |
| ↳ `usecases/` | 按业务动作编排步骤和事务，调用领域规则 | `LoginUser`、`RegisterUser` |
| ↳ `infra/` | 实现端口，处理存储、第三方调用、跨模块适配和数据转换 | SQLite 仓储、`UserRow`、`UserMapper` |
| ↳ `api/` | 接收请求或消息，校验输入、调用用例、转换响应 | HTTP 处理器、CLI 命令、消息消费者 |
| ↳ 模块根文件 | 提供模块公开接口（facade），仅导出查询、事件和装配工厂 | `__init__.py`、`mod.rs`、`module.go` |
| `platform/` | 提供与业务无关的技术设施 | HTTP 服务、消息客户端、日志和追踪 |
| ↳ `db/` | 管理数据库连接和事务，具体业务表由模块维护 | 连接池、超时设置、事务句柄 |
| `apps/<入口>/` | 每个可执行程序在此读取配置、装配模块、注入实现并启动 | `server/main.py`、后台任务入口 |
| `web/` | 独立构建和发布前端 | 前端依赖、构建配置、`src/` |
| ↳ `src/app/` | 初始化应用，组织路由和全局上下文 | 路由表、Provider |
| ↳ `src/pages/` | 按页面组合多个功能 | 登录页、账户页 |
| ↳ `src/features/<业务>/` | 封装单个前端功能的接口、状态和界面 | `auth/api.ts`、`auth/model/`、`auth/ui/` |
| ↳ `src/shared/` | 提供前端通用能力和全局样式 | 生成的客户端类型、通用组件、CSS 变量 |
| `tests/` | 从公开入口验证跨模块行为与协议契约 | 登录端到端测试、响应契约测试 |

## 关键架构决策

### 业务边界与依赖方向

```mermaid
flowchart LR
    apps["apps · 组装根"] --> api["api · 入站适配"]
    apps --> infra["infra · 出站适配"]
    api --> usecases["usecases · 用例编排"]
    usecases --> domain["domain · 规则与端口"]
    infra --> domain
    infra --> platform["platform · 技术设施"]
    domain --> kernel["kernel · 共享原语"]
    api --> protocol["protocol · 外部契约"]
```

图中箭头表示主要静态依赖。运行时，用例通过注入的端口调用具体实现。全部允许关系见[规范 §3](src/.arch/ARCHITECTURE.md#3-依赖方向与依赖反转)。

### 为什么把端口放在 domain

以订单确认前查询客户状态为例。订单模块在 `order/domain/ports` 声明自己需要的 `CustomerDirectory.is_active` 接口。`order/usecases` 决定何时查询，`order/infra` 调用客户模块的公开接口并转换类型，`apps/` 在启动时注入实现。

这样，用例和适配器都依赖领域层声明的接口，适配器无需导入用例层。代价是仅服务用例编排的接口也会进入领域目录。端口可用 Rust trait、Go interface、Python Protocol 或 C++ 抽象接口实现。

### 模块边界与测试

- **跨模块协作**保持有向无环。同步查询只允许本模块的 `infra` 或 `api` 引用另一个模块的公开接口。异步通知走事件。各模块独占自己的表。
- **边界类型**分别表达传输、领域与存储语义，由适配器负责转换和错误翻译。领域规则做纯内存单元测试，用例使用内存替身，设施和入口做集成与契约测试。
- **Web 前端**按 `app → pages → features → shared` 单向组织。功能之间不直接导入，由页面组合。客户端类型从 `protocol/` 生成，全局样式集中管理。
- 小项目可从单文件起步，**按需拆分**，扩展为目录、包或服务时，重新核对路径规则和依赖方向。

## 自动化范围

检查器根据文件路径识别所属层，通过静态解析提取引用。复杂导入、动态调用和未配置的布局可能漏检，文本匹配也可能误报。可选的函数与类型规模检查对 Python 使用 AST，对其他语言使用近似估算。单一职责、运行时无 IO、测试质量和开发顺序需要额外验证。

| 客户端 | 配置文件 | 编辑前保护 | 增量反馈 | 终检失败 |
|---|---|---|---|---|
| [Antigravity](https://antigravity.google/docs/hooks/) | `.agents/hooks.json` | 文件工具请求确认 | `PreInvocation` | `continue` |
| [Codex](https://learn.chatgpt.com/docs/hooks) | `.codex/hooks.json` | 拒绝修改受保护路径的 `apply_patch` | `PostToolUse` | `block` |
| [Claude Code](https://code.claude.com/docs/en/hooks) | `.claude/settings.json` | 编辑工具请求确认 | `PostToolUse` | `block` |

编辑前保护只覆盖已匹配的工具。Stop 复核相对 HEAD 的受保护文件和已提交测试改动，无法区分本轮修改与用户已有改动。首次安装或升级后请先复核配置变更。当前回归测试使用临时项目和模拟客户端事件，可用 `python -m unittest discover -s tests -v` 运行。

## 待办

- [ ] 输出源码分类覆盖率和未归类文件清单，区分“没有发现违规”和“没有识别到业务模块”。
- [ ] 在三个客户端中分别验证安装、触发、反馈与停止重试。

[MIT License](LICENSE)
