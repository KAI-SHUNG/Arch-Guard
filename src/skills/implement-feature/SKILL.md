---
name: implement-feature
description: 在 Rust Workspace 中新增功能、创建业务模块或跨层修改时，按架构边界由内而外分步实现并验证。
---

# 实现功能（Rust Workspace）

先读 `.arch/ARCHITECTURE.md` 与根目录 `AGENTS.md`。若启用架构图（`architecture/components.mmd`），先读 `.arch/UML.md` 并核对模块边界与依赖方向（改动架构图须经维护者确认并过 `--design`）。

## 执行顺序（只处理本次涉及的层）

1. **规划**：确认归属 `modules/<biz>`、需要的 `domain` 端口 trait、跨模块调用（若需要，须先在 `components.mmd` 声明）及文件清单。
2. **契约（如有外部接口变更）**：先更新 `crates/protocol`。
3. **领域层（`domain`）**：先写不变量与边界单测（`#[cfg(test)]`），实现值对象、实体、错误与端口 trait；跑通单测与 `python .arch/arch_check.py --changed HEAD`。
4. **用例层（`usecases`）**：用内存 Fake 实现端口，先写成功/拒绝/异常分支测试，再实现单动词用例；跑绿测试与增量检查。
5. **设施与入口（`infra` → `api` → `lib.rs` → `apps/*`）**：实现端口与 `Row ↔ Entity` 映射、在边界翻译驱动错误、在 `api` 映射 DTO 与状态码、在 `lib.rs` 导出最小公开面并在 `apps/*` 装配，补齐集成与 E2E 测试。
6. **终检**：运行 `python .arch/arch_check.py`、`cargo clippy --workspace --all-targets -- -D warnings` 与 `cargo test --workspace`，全部通过后再交付。
