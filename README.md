# Arch-Guard

给 AI 编程助手和开发者共用的架构规范、静态检查器和项目钩子。默认采用模块化单体，适合需要长期演进、包含业务规则和外部 IO 的应用，可配独立 Web 前端。

**按业务拆模块，模块内按职责分层，依赖指向业务规则。** 例如 `AuthHandler` 的归属是 `modules/auth/api/`，登录用例在 `auth/usecases/`，账户锁定规则在 `auth/domain/`。切换数据库时，改动集中在 `auth/infra/` 和启动装配处。

[完整架构规范](src/.arch/ARCHITECTURE.md) · [Agent 入口](src/AGENTS.md) · [项目配置](src/.arch/config.toml) · [内置规则](src/.arch/defaults.toml) · [安装器](install.py)

## 快速接入

需要 Python 3.11+，只用标准库。请确保客户端运行钩子时能通过 `python` 找到该解释器。Git 用于增量检查和识别已提交的受保护文件。

在 Arch-Guard 源码目录运行。以 Rust 项目为例，省略 `--language` 时使用通用布局。

```sh
python install.py init ../my-project --language=rust
cd ../my-project
python .arch/arch_check.py
```

首次安装默认接入三个客户端。只接入指定客户端时，可重复传入 `--agent`。

```sh
python install.py init ../python-project --language python --agent codex --agent claude
python install.py upgrade ../python-project
```

这两条命令均从 Arch-Guard 源码目录执行。重复安装可追加客户端。升级沿用已经启用的客户端。安装器仅写入套件文件和入口，不创建业务目录，不复制源仓库的 `.git`。

### 安装后的项目

```text
my-project/
├── AGENTS.md                 # 每项任务先通读完整规范，含修 Bug。开发流程只维护在这里
├── CLAUDE.md                 # Claude Code 导入 @AGENTS.md
├── .arch/
│   ├── ARCHITECTURE.md       # 完整规范
│   ├── arch_check.py         # 静态检查器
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

### 只编辑 config.toml

初始化生成[带注释的配置](src/.arch/config.toml)，只启用 `[project].language`。其余选项的注释显示初始化时该语言的实际默认值。例如，Rust 项目会显示 `# modules = "crates"`。只需取消节名和要修改的选项前的 `#`，保存后下次检查即生效。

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

以下示例将 Rust 项目的文件上限改为 500 行、命名问题改为警告，并在架构检查后追加 Rust 测试。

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

### 升级与旧配置迁移

首次升级时，若没有 `config.toml`，安装器将旧 `architecture.toml` 和 `gate.json` 中的差异迁入新配置，旧文件保留作备份，运行时不再读取。架构检查固定先运行一次，原有附加命令继续执行。升级后请复核自定义层路径和命令。

安装器更新规范、检查器、钩子及受管技能。请将团队指令写在 `AGENTS.md` 的受管区块之外。`CLAUDE.md` 的原有内容保留。客户端钩子沿用各自要求的 JSON 格式，`manifest.json` 仅记录安装状态。

维护者可以直接编辑 `config.toml`。默认保护范围包括此文件，Stop 会报告它相对 HEAD 的变更。请在审核设置后单独提交，再启动 Agent 开发任务。

### 检查接入效果

在目标项目根目录选择一个真实业务文件，先核对其模块、层和引用解析。

```sh
python .arch/arch_check.py --explain crates/auth/src/domain/user.rs
python .arch/arch_check.py --changed HEAD
python .arch/arch_check.py
```

- **先看分类。** 若显示“未归类”，先核对 `.arch/config.toml` 的 `[project]`，特殊布局可覆盖 `[[layers]]` 和 `[resolve]`。未归类文件不做依赖检查，全量通过也不能说明覆盖了全部业务代码。
- **增量只看变更文件**，跳过模块环检测。Git 或基准不可用时回退到全量。全量检查退出码为 `0` 通过、`1` 违规、`2` 配置或参数错误。`--explain` 用于诊断。
- **试用配置** 可用 `python .arch/arch_check.py --config candidate.toml` 临时替代项目覆盖文件，仍继承内置规则。配置错误会指出问题并退出。
- **启用前检查脚本和命令。** 按客户端要求信任项目和钩子。Codex 可用 `/hooks` 查看。钩子有重试上限，需强制合并检查时请在 CI 独立运行全量命令。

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

图中箭头表示主要静态依赖。运行时，用例通过注入的端口调用具体实现。全部允许关系见[规范 §3](src/.arch/ARCHITECTURE.md#3-依赖方向与依赖反转d1-核心)。

| 位置 | 职责与约束 |
|---|---|
| `modules/<业务>/domain` | 实体、值对象、业务规则、事件和端口。保持纯内存，只依赖共享原语 |
| `usecases` | 按业务动作组织用例，编排权限、事务和结果，依赖领域与共享原语 |
| `infra` | 实现端口，处理数据访问、第三方调用和跨模块适配。独立维护持久化模型 |
| `api` | 校验请求、调用用例、映射响应。可引用领域类型、协议与平台设施，业务判断归领域层 |
| 模块根 `facade` | 只导出必要的查询、事件和装配工厂。跨模块只允许 `infra/api` 引用对方公开面 |
| `apps/` 与 `platform/` | 每个可执行入口负责配置和装配。平台提供连接池、网络、消息和遥测能力，业务模块拥有自己的表 |
| `protocol/` 与 `kernel/` | 前者管理外部契约与生成代码。后者只收录无业务语义、无 IO、至少三个模块共享的原语 |

### 为什么把端口放在 domain

以订单确认前查询客户状态为例，`CustomerDirectory.is_active` 是订单模块需要的能力。

- **初版**允许订单模块的用例层定义这项能力，再由 `apps/` 将客户模块的公开接口接进来。
- **当前约定**在 `order/domain/ports` 定义接口，由 `order/infra` 调用 `customer` 的公开面并转换类型，`apps/` 负责注入。`order/usecases` 仍负责决定何时查询。

两者都能实现依赖反转。统一端口位置后，新增适配器有固定去处，`infra` 也无需反向依赖 `usecases`。代价是仅服务用例编排的接口也会进入领域目录。对于纯计算库或小型工具，可以保留依赖原则，按实际边界裁剪目录。

### 演进与质量

- **跨模块**保持有向无环。同步查询走窄接口，异步通知走事件。各模块拥有自己的表，避免跨模块直接读写。
- **边界类型**分别表达传输、领域与存储语义，适配器负责转换和错误翻译。领域层做纯单元测试，用例层使用内存 Fake，设施与入口做集成和契约测试。
- **语言映射**可用 Rust trait、Go interface、Python Protocol 或 C++ 抽象接口实现端口。小项目从单文件起步，拆成目录或包时重新核对路径规则。
- **Web** 可独立构建。`web/src/app → pages → features → shared`，页面组合功能，功能之间不直接导入。客户端类型由协议生成，全局样式集中管理。
- **职责和规模**用职责后缀明确角色。默认文件上限为 400 非空行。函数长度、嵌套、参数和公开方法数可在 `[limits]` 中启用。Python 使用 AST，其他语言按常见语法估算，复杂签名、宏、模板和内联表达式需要用语言工具或评审核实。

## 自动化范围

检查器按路径和静态文本解析 Python、Go、Rust、C/C++、JS/TS 等源码，检查可识别的依赖方向、跨模块访问、禁用库与模块环，并匹配命名、文件长度及抑制注释。复杂导入、动态调用和未配置的布局可能漏检，文本匹配也可能误报。单一职责、运行时无 IO、测试质量和开发顺序需要额外验证。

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
