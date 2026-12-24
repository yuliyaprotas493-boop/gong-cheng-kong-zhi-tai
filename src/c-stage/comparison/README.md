# C3/C7 评测对比表（comparison）

## 文件边界与接口

- 归属目录：`src/c-stage/comparison/`。不修改公共入口、账本、权限、调度、包依赖。
- 目录组成：5 个文件。
  - `index.ts`：公开出口，再导出 `ComparisonTable`、类型 `ComparisonRow`、`formatValue`、`formatDelta`。
  - `ComparisonTable.tsx`：纯展示组件，React 19 + TypeScript，无外部依赖，样式内联。
  - `comparisonLogic.ts`：值格式化、变化与方向口径。
  - `comparisonLogic.test.mjs`：逻辑测试。
  - `README.md`：本说明。
- Props：`{ rows: ComparisonRow[]; scores?: boolean }`。
- 行类型：`ComparisonRow = { label: string; before: number | null; after: number | null; unit: string }`。
- 列：指标 | 之前 | 之后 | 变化。

## 工作台接入

`src/ui/DecisionRooms.tsx` 在建议可见后才会读取专业判断中的 `assessments`。评分模式 `scores` 按方案并列展示近期和长期评分，保留已排除标记，空评分显示待核对。两个维度不代表改进前后的效果，故该模式不展示变化列。当前宿主未提供同组前后测量数据，不构造模拟增长。默认评测模式仍可供同组指标使用。

在根目录运行 `node --test src/c-stage/*/*.test.mjs`，并在构建后运行 `python3 -B scripts/test-company-desk-browser.py` 验证盲选隐藏、键盘访问和方案逐项映射。设置 GOAL_SCREEN_DIR 可保存当前工作台截图。原工位截图保留在上游提交 `738a9c8`。

## 默认评测模式展示规则与验收口径

1. 空值、零值与方向
   - `0` 是有效测量值，必须显示为 `0` 加 `unit`；禁止用 `!before`/`!after` 把 `0` 误判为空值（工位约定，依据来源 1、2、6）。
   - `null` 显示「待核对」；`before` 或 `after` 任一为 `null` 时，变化列也显示「待核对」，不显示箭头、涨跌文字或百分比。
   - 当前输入合同只有 `number | null`，无法区分「未测」与「测量失败」；两者均映射为 `null -> 待核对`。三态完整区分需上游扩展状态字段（未核实/待上游确认）。
   - 非空变化使用箭头 + 文字表达方向：`after > before` 为「↑ 上升」，`after < before` 为「↓ 下降」，`after === before` 为「→ 持平」；颜色只能辅助，不能作为唯一编码。

2. 绝对变化与相对变化
   - 绝对变化为 `after - before`，必须带符号并附单位：正数显式加 `+`，负数保留 `-`，零显示为 `0` 加单位。
   - 当 `unit` 为 `%` 或 `％` 时，绝对变化按任务书约定以「百分点」为单位标注，不再写 `%`；前后值仍按 `%` 显示，相对变化仍以 `%` 表示。该口径为任务书约定，不属于调研来源结论。
   - `before > 0` 时，同时显示绝对变化与相对变化，不用百分比替代绝对值（依据来源 3）。相对变化口径为 `((after - before) / before) × 100%`，分母为 `before`，保留 1 位小数（分母口径依据来源 2、6；1 位小数为工位约定）。
   - `before === 0` 时不计算百分比；变化列显示带符号的绝对变化（单位按上述口径）并注明「基线为零」。`before === 0` 且 `after === 0` 时同样不计算百分比，显示绝对变化 `0` 和「基线为零」。
   - `before < 0` 时，变化列当前按「待核对」处理，不计算相对百分比，也不输出方向；负基线的业务语义与最终展示口径待上游确认。
   - `after === before` 且 `before > 0`：绝对变化为 `0`、相对变化为 `0.0%`，方向为「→ 持平」。

3. 数字、长文本与响应式
   - 数值列右对齐、永不截断、不换行，使用等宽数字排布（`font-variant-numeric: tabular-nums` 为工位约定）。
   - 指标 `label` 单行省略号，并通过 `title` 提供全文；数字列不做省略号（依据来源 5，结合工位合同）。
   - 表格放在自身滚动容器内：容器 `max-width: 100%; overflow-x: auto;`，表格设置合理最小宽度；390px 宽下页面本身不被撑破，横向滚动只发生在表格容器内（依据来源 4）。
   - 首列粘性（sticky left）便于横向滚动时保持指标上下文；数值列保持不截断（依据来源 4）。
   - 使用语义化 `table`、`thead`、`th scope="col"`，行指标使用 `th scope="row"`；需要时补充 `caption`/`aria-label`（工位合同；完整无障碍审计未核实）。

4. 空状态
   - `rows` 为空时显示空状态「暂无可对比数据」，不伪造零值、趋势或百分比。

## 调研结论与来源编号逐条映射表

来源均由统筹提供，只借鉴展示机制，不复制代码。逐条映射如下：

| 来源编号 | 来源要点 | 本目录落地/取舍 |
|---|---|---|
| 1 | 零显示 `0`；空值显示 `-`；零基线涨跌只给箭头不给百分比；任一为空不给趋势。 | `0` 原样显示为 `0` + `unit`；空值统一显示「待核对」（文案按工位约定，不采用 `-`）；任一为 `null` 时不输出方向或百分比；`before === 0` 不计算相对百分比。 |
| 2 | 区分零/缺失/不适用；缺失不得画成零；百分比变化须注明口径。 | `0` 与 `null` 分开处理，`null` 不参与趋势或百分比；相对变化分母固定为 `before` 并保留 1 位小数；`before < 0` 当前显示「待核对」，不计算相对变化。 |
| 3 | 前后对比同时显示绝对值，不用百分比掩盖小基数。 | `before > 0` 时同时显示带符号绝对变化与相对变化；零基线只显示绝对变化并注明「基线为零」。 |
| 4 | 表格在自身容器横滚、首列粘性、数字永不截断；WCAG 1.4.10 二维布局例外。 | 自身容器 `overflow-x: auto`，首列 sticky left，数值右对齐且 nowrap；该来源只作为布局依据，不构成完整合规认证。 |
| 5 | 单行溢出指南支持长文本省略方案。 | `label` 单行省略并通过 `title` 提供全文；数值列不省略、不截断。 |
| 6 | 零/未测/测量失败三态区分，百分比带分母口径。 | 零与空值已区分；相对变化分母取 `before`；受当前 `number \| null` 输入合同限制，未测与测量失败暂都映射为 `null -> 待核对`，完整三态需上游扩展。 |

其余工位/任务书约定（非上述来源结论）：`待核对` 文案、相对百分比保留 1 位小数、`%`/`％` 单位下绝对变化以「百分点」标注、带符号绝对变化、箭头 + 文字、空状态文案、内联样式、无外部依赖、纯展示边界，以及 390px/1440px 双尺寸验收截图，均按工位与任务书要求落地。

## 测试与验收

- 逻辑测试命令：`node --test src/c-stage/comparison/comparisonLogic.test.mjs`。
- 逻辑测试结果：测试已跑通。
- 逻辑测试覆盖重点：`before`/`after` 为 `null`、双 `null`、零值、`before === 0`（含 `after === 0`）、带符号绝对变化、正常相对百分比、正/负/零变化、`before < 0` 显示「待核对」。
- 截图真看重点：390px 宽下页面无横向溢出、表格容器内可横滚、首列 sticky、数字不截断、长 label 省略且有 `title`、空 rows 显示「暂无可对比数据」、空值/零值/零基线/涨跌/持平显示符合上述规则。

## 来源（仅使用统筹提供的白名单）

1. Sprout Seeds 数据可视化规范：零显示 0、空值显示 -、零基线涨跌只给箭头不给百分比、任一为空不给趋势：https://seeds.sproutsocial.com/patterns/dataviz/
2. 数据可视化基础：区分零/缺失/不适用、缺失不得画成零、百分比变化须注明口径：https://design.master.co/foundations/data-visualization
3. 前后对比最佳实践：同时显示绝对值、不用百分比掩盖小基数：https://www.reochart.com/before-after-chart-generator
4. 响应式表格：表格在自身容器横滚、首列粘性、数字永不截断、WCAG 1.4.10 二维布局例外：https://www.zspacelabs.com/blogs/responsive-table-design
5. Chrome 官方单行溢出指南：https://developer.chrome.com/docs/modern-web-guidance/guides/ui-atoms/single-line-overflow
6. 智囊团研判 01 C3/C7 段：零/未测/测量失败三态区分，百分比带分母口径：https://magrios.com/blog/market-dashboards-that-lie-less

## 未核实项

- 未核实：当前 props 无法区分「未测」与「测量失败」；二者都映射为 `null`，三态完整区分需上游扩展。
- 未核实：`before < 0` 的业务百分比语义与最终展示要求；当前实现仅按「待核对」处理，后续调整需上游确认。
- 未核实：完整 WCAG、屏幕阅读器、键盘焦点审计未执行；来源 4 的二维布局例外仅作为设计依据。
