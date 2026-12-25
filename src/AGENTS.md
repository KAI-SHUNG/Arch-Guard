# Arch-Guard（Rust Workspace）开发约定

**开始非平凡修改或跨层开发前，先读 `.arch/ARCHITECTURE.md` 并核对 `.arch/config.toml`。** 新增功能或新建模块时使用 `implement-feature` 技能。

## 1. 渐进演进与轻草图原则

- **先薄后厚，拒绝过早设计**：只建当前功能真正用到的最小 crate 和文件（小模块优先单文件 `domain.rs` / `usecases.rs` / `infra.rs`，复杂度增长后再拆目录），不提前空建未开工模块或空壳目录。
- **草图可改、测试为真**：若启用 `architecture/components.mmd`，将其视为宏观构图草图——思考或实现时不得擅自修改；编码中若发现边界划分不合理，主动向维护者说明并获准后当场修改（改后运行 `python .arch/arch_check.py --design`）。把核心业务不变量写进自动化测试，不强求长篇前期文档与代码逐行同步。

## 2. 由内而外、先测后写

1. **先定范围**：读目标模块的 `src/lib.rs`、`domain` 端口与 `apps/` 装配，明确归属模块和受影响层。
2. **由内而外推进**：只处理本次涉及的层，顺序为 `crates/protocol` → `domain` → `usecases` → `infra` → `api` / `lib.rs` → `apps/*`。
3. **测试先行**：
   - 修 Bug：先写复现失败测试，再修复并保留测试。
   - `domain` 与 `usecases`：先写纯内存单测 / 内存 Fake 用例测试，跑绿后再外扩到 `infra` 与 `api` 集成/契约测试。
   - 每完成一层跑一次 `python .arch/arch_check.py --changed HEAD`。
4. **终检交付**：结束前执行 `python .arch/arch_check.py`、项目 `cargo clippy` 与 `cargo test --workspace`，复核 `git status` 后报告结果。

## 3. 红线

- 禁止修改受保护文件（`.arch/`、`AGENTS.md`、钩子配置、Clippy/CI、已提交测试）来绕过检查。
- 生产代码禁止添加 `#[allow(...)]` / `#![allow(...)]`、禁止用 `todo!()` 或删断言假装通过。
- 规则与需求真实冲突时立即停止，列出冲突与备选方案请维护者裁决。
