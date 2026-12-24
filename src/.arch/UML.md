# AI 如何设计、实现和维护 UML

在启用 UML 的项目中，收到第一个业务需求时由 AI 创建图。空项目无需预先虚构业务。只改文案或排查问题不用建图。图在项目根目录 `architecture/` 下，随源码提交。只使用下面的 PlantUML 子集，不需要安装绘图软件。每个文件一张图，UTF-8，普通注释以单引号开头，禁止 include 和宏。

## 四张图的最小 Rust 示例

先写 `architecture/usecases.puml`，用稳定的英文标识关联参与者和行为。多行为计划的验收条件中写明对应的用例 ID。

```plantuml
@startuml
actor Buyer
usecase "买家下单" as Place
Buyer --> Place
@enduml
```

在 `architecture/components.puml` 中确定业务模块目录。目录取自 `--explain` 输出的模块字段。用 `Orders ..> Customers` 允许跨模块静态依赖，仍须遵守分层和公开面规则。运行时事件只写入时序图。

```plantuml
@startuml
component "crates/order" as Orders
@enduml
```

用 `architecture/modules/order/classes.puml` 确定每个类型的位置。`' @file` 作用到下一个位置声明。标识全局唯一，同名类可写成 `class "Order" as SalesOrder`。每个方法单独一行，只写参数及返回类型，不写 self，Rust 单元返回值写 `()`。用 `+id: u32` 声明字段。Rust 的 struct 用 class，trait 用 interface，枚举用 enum。

```plantuml
@startuml
' @file crates/order/src/domain.rs
interface Store {
  +save(id: u32): bool
}
' @file crates/order/src/infra.rs
class DiskStore
DiskStore ..|> Store
' @file crates/order/src/usecases.rs
class CreateOrder {
  +execute(id: u32): bool
}
CreateOrder ..> Store
@enduml
```

每个用例一个 `sequences/<用例ID>.puml`。例如 `architecture/modules/order/sequences/Place.puml`。实线调用已声明的方法，虚线返回结果。用 alt、else、opt、loop、par、group 和 end 表达分支。用测试验证拒绝时没有写入等关键约束。

```plantuml
@startuml
actor Buyer
participant CreateOrder
participant Store
Buyer -> CreateOrder : execute(id)
alt 允许下单
  CreateOrder -> Store : save(id)
else 拒绝下单
  CreateOrder --> Buyer : rejected
end
@enduml
```

## 设计和实现的切换

以下选项均加在 `python .arch/arch_check.py` 之后。

- `--design` 在写代码前检查四种图、目录归属、标识引用、接口关系、组件环和场景调用。确认范围后运行 `--lock-design`。已有仓库中与 HEAD 一致的已提交图也视为锁定。
- `--impact Store` 或 `--impact crates/order/src/domain.rs` 列出依赖它的设计、代码位置和时序图。只更新受影响的图。前置编辑保护会拦住改图。经维护者明确同意后用 `--revise-design` 开始修改，改完重新锁定。该命令本身无法证明授权。
- 实现时按 AGENTS.md 执行 TDD。用 `--changed HEAD` 检查改动。更改图或模块清单会扩大检查范围。无参数执行全量检查，比较已归类非测试源码的模块、跨模块导入、类型、文件位置、已声明成员和接口实现。增量检查不能代替全量检查。
- Python 使用 AST。Rust 使用轻量语法匹配，类型、impl 和 trait 实现放在同一文件。Go、C++、TS/JS 只匹配常见声明。宏、复杂泛型、条件编译、跨文件实现和动态类型可能漏检或误报。直接类依赖用于影响分析，实际协作、额外成员、可见性细节和时序由审查者结合编译器和测试验证。未归类源码不参与结构对照，请先核对布局。

## 独立审查

主线程完成测试后运行 `--review`，把输出中的摘要和原始需求、受影响的图、任务清单、差异及实际测试结果交给一个独立只读子智能体。不要让它改实现、图或测试。已有通过记录只对相同输入有效。

审查者逐项核查原始需求和用例，检查承诺的任务有无遗漏、真实入口和装配是否可达、分支顺序、禁止的副作用以及测试断言。缺证据选 UNVERIFIED，有偏差选 FAIL，充分满足才选 PASS。不要根据主线程的完成总结下结论。无需再次派发。最终消息仅用下列格式，替换摘要、结论和依据。

```text
ARCH_REVIEW <64位摘要> PASS Place 拒绝路径见 usecases.rs 第 12 行，reject_order 验证 save 调用为零
```

Codex 和 Claude Code 通过 SubagentStop 收取。Antigravity 子智能体用 send_message 向父会话发送同样的文本。主线程等待后重跑 `--review`。Stop 会复核，重试耗尽只结束对话。客户端未启用相关钩子、无法派发或没有合格回执时报告未验证。设计锁和审查记录保存在本地 `.arch/.state/`，防止意外偏离，无法防御能任意改写工作区或伪造事件的进程。
