# 功能模块包/部件图（`architecture/components.mmd`）

启用架构图（`.arch/config.toml` 中 `[uml] required = true` 或项目已有 `architecture/components.mmd`）时，用这一张 Mermaid 图定义**软件的功能分层与依赖方向**，而不是重复列出磁盘文件夹。

- **物理目录保持扁平**：磁盘上业务 crate 都平级放在 `modules/*` 下，不嵌套文件夹。
- **逻辑架构在图中分层**：用 `subgraph ID["<功能层名称>"] ... end` 把扁平模块划分成订单编排层、履约配送层、商品与库存层、基础身份层等功能包，再用箭头明确层与层、模块与模块之间**允许的依赖方向**。

## 语法与示例

使用标准 Mermaid `flowchart` 子集（UTF-8，`%%` 开头为注释，文件内不加 Markdown 代码围栏，禁止 `subgraph` 嵌套）：

```mermaid
flowchart TD
  subgraph OrderLayer["订单编排层"]
    Order["modules/order"]
  end

  subgraph FulfillmentLayer["履约配送层"]
    Shipping["modules/shipping"]
  end

  subgraph GoodsLayer["商品与库存层"]
    Catalog["modules/catalog"]
    Inventory["modules/inventory"]
  end

  subgraph IdentityLayer["基础身份层"]
    Auth["modules/auth"]
  end

  %% 包级依赖方向（宏观功能分层，禁止反向与循环）
  OrderLayer -->|创建发货单| FulfillmentLayer
  OrderLayer -->|查价与预占库存| GoodsLayer
  OrderLayer -->|校验用户身份| IdentityLayer
  FulfillmentLayer -->|核对出库库存| GoodsLayer

  %% 同包内组件如需协作，也需显式连线
  Catalog -->|查询可售余量| Inventory
```

- 支持的箭头：`-->`、`-.->`、`==>`，均可带说明标签（如 `-->|查价与预占|`、`-- 查价与预占 -->`）。
- 可按需把 `apps/*`（如 `apps/server`、`apps/worker`）或 `crates/*` 放入对应 `subgraph` 连线；未放入图中时，它们仅受基础分层规则（`Depend.Layer`）约束。

## 依赖规则（`Diagram.Component`）

1. **包级箭头**（`OrderLayer --> GoodsLayer`）：允许源包内组件单向依赖目标包内组件；反向依赖自动被拦截，且包级依赖图必须无环。
2. **组件级箭头**（`Catalog --> Inventory`）：用于更精细的模块级授权，或同一逻辑包内部组件之间的依赖（同包内组件不会自动互通，需显式连线）。
3. **模块覆盖（支持分阶段迭代）**：代码里实际存在的 `modules/*` 业务模块必须在图中声明；图中提前规划但尚未开工的模块不会报错，允许先定全盘架构再逐个模块落地。

## 校验与定位（轻草图、零手动状态）

- **轻草图，不是死水泥**：`architecture/components.mmd` 只表达宏观功能分层与允许的单向依赖；编码中一旦发现模块边界或依赖方向不合理，应主动提出并经维护者确认后当场改图，不要硬迁就旧图写出扭曲代码。
- `python .arch/arch_check.py --design`：仅校验 `architecture/components.mmd` 的语法与包/组件两级无环性。
- **修改保护**：`architecture/components.mmd` 受编辑前保护（`PreToolUse`），防止非规划期擅自改图绕过检查。
- **按事实触发门禁**：仅修改图或文档时，`Stop` 仅校验 `--design`，不跑代码与测试门禁；修改 `.rs` 或 `Cargo.toml` 时自动运行全量检查。
