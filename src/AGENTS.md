# Arch-Guard（Rust Workspace）开发约定

**开始非平凡修改或跨层开发前，先读 `.arch/ARCHITECTURE.md` 并核对 `.arch/config.toml`。** 新增功能或新建模块时使用 `implement-feature` 技能。

## 1. 包/部件图（仅在启用 UML 时）

当 `.arch/config.toml` 中 `[uml] required = true` 或存在 `architecture/components.mmd` 时，先读 `.arch/UML.md`：
- **思考与纯讨论**：不得擅自修改 `architecture/components.mmd`。
- **规划与调整边界**：经维护者明确同意后更新 `architecture/components.mmd`（Mermaid），并运行 `python .arch/arch_check.py --design` 确认语法与包/组件两级无环。
- **编码实现**：不得为通过检查私自改图，必须先向维护者说明影响并获准后再调整。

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
