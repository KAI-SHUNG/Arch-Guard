# Arch-Guard

给 AI 编程助手和开发者共用的架构规范、静态检查器和项目钩子。默认采用模块化单体，适合需要长期演进、包含业务规则和外部 IO 的应用，可配独立 Web 前端。

**按业务拆模块，模块内按职责分层，依赖指向业务规则。** 例如 `AuthHandler` 的归属是 `modules/auth/api/`，登录用例在 `auth/usecases/`，账户锁定规则在 `auth/domain/`。切换数据库时，改动集中在 `auth/infra/` 和启动装配处。

[完整架构规范](src/.arch/ARCHITECTURE.md) · [Agent 入口](src/AGENTS.md) · [默认规则](src/.arch/architecture.toml) · [安装器](install.py)

## 快速接入

需要 Python 3.11+，只用标准库。请确保客户端运行钩子时能通过 `python` 找到该解释器。Git 用于增量检查和识别已提交的受保护文件。

在 Arch-Guard 源码目录运行，最后一个路径指向你的项目。

```sh
python install.py init ../my-project
cd ../my-project
python .arch/arch_check.py
```

首次安装默认接入三个客户端。只接入指定客户端时，可重复传入 `--agent`。

```sh
python install.py init ../my-project --agent codex --agent claude
python install.py upgrade ../my-project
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
│   ├── architecture.toml     # 项目自定义规则
│   ├── gate.json             # 项目自定义终检命令
│   ├── hooks/                # 共享检查逻辑与各客户端适配器
│   └── manifest.json         # 版本、启用的客户端、受管文件
├── .agents/                  # Antigravity 钩子，Antigravity 与 Codex 共用的技能
├── .claude/                  # Claude Code 钩子与技能
└── .codex/                   # Codex 钩子
```

升级会更新规范、检查器、适配器和受管技能，保留已有 `architecture.toml` 和 `gate.json`。请把项目专属指令写在 `AGENTS.md` 的 Arch-Guard 标记区块之外。安装器保留已有 `CLAUDE.md` 内容，合并各客户端 JSON 配置。遇到同名的非受管技能或无法解析的配置时，会在写入前报错。

**旧项目迁移**　升级保留项目配置。采用新目录名时，请同步重命名后端用例目录及其导入，并在 `.arch/architecture.toml` 的 `[[layers]]`、`[allow]` 和 `[forbid_imports]` 中将原用例层统一改为 `usecases`。顶层 `apps/` 和前端 `web/src/app/` 保持不变。

### 检查接入效果

在目标项目根目录选择一个真实业务文件，先核对其模块、层和引用解析。

```sh
python .arch/arch_check.py --explain modules/auth/domain/user.py
python .arch/arch_check.py --changed HEAD
python .arch/arch_check.py
```

- **先看分类。** 若显示“未归类”，调整 `.arch/architecture.toml` 的 `[[layers]]` 和 `[resolve]`。未归类文件不做依赖检查，全量通过也不能说明覆盖了全部业务代码。
- **增量只看变更文件**，跳过模块环检测。Git 或基准不可用时回退到全量。全量检查退出码为 `0` 通过、`1` 违规、`2` 配置或参数错误。`--explain` 用于诊断。
- **按需补充终检命令。** 默认 [gate.json](src/.arch/gate.json) 只运行架构检查。可在 `commands` 中追加项目实际使用的 linter 和测试命令，每条命令写成参数数组，以项目根目录为工作目录。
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
- **职责和规模**用职责后缀明确角色。默认文件上限为 400 非空行。函数长度、嵌套、参数和公开方法等指标见完整规范，需项目工具或评审落实。

## 自动化范围

检查器按路径和静态文本解析 Python、Go、Rust、C/C++、JS/TS 等源码，检查可识别的依赖方向、跨模块访问、禁用库与模块环，并匹配命名、文件长度及抑制注释。复杂导入、动态调用和未配置的布局可能漏检，文本匹配也可能误报。单一职责、运行时无 IO、测试质量和开发顺序需要额外验证。

| 客户端 | 配置文件 | 编辑前保护 | 增量反馈 | 终检失败 |
|---|---|---|---|---|
| [Antigravity](https://antigravity.google/docs/hooks/) | `.agents/hooks.json` | 文件工具请求确认 | `PreInvocation` | `continue` |
| [Codex](https://learn.chatgpt.com/docs/hooks) | `.codex/hooks.json` | 拒绝修改受保护路径的 `apply_patch` | `PostToolUse` | `block` |
| [Claude Code](https://code.claude.com/docs/en/hooks) | `.claude/settings.json` | 编辑工具请求确认 | `PostToolUse` | `block` |

编辑前保护只覆盖已匹配的工具。Stop 复核相对 HEAD 的受保护文件和已提交测试改动，无法区分本轮修改与用户已有改动。首次安装或升级后请先复核配置变更。当前回归测试使用临时项目和模拟客户端事件，可用 `python -m unittest discover -s tests -v` 运行。

## 待办

- [ ] 提供语言预设，例如 `python install.py init ../my-project --language=rust`（规划中）。为 Rust 多 crate、Python `src/<包>/<模块>` 等布局配置模块识别和依赖解析。
- [ ] 输出源码分类覆盖率和未归类文件清单，区分“没有发现违规”和“没有识别到业务模块”。
- [ ] 在三个客户端中分别验证安装、触发、反馈与停止重试。

[MIT License](LICENSE)
