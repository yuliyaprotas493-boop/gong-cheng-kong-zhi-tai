# C1/C5 依赖图纯展示组件

## 1. 范围与文件

- 目录限定为 `src/c-stage/graph/`。
- React + TypeScript 纯展示组件；仅使用 React 类型与内联样式，不引入 CSS 文件、React Flow、dagre 或其他第三方图库。
- 不请求数据、不写存储、不修改 `nodes`，不提供加载态、编辑态或调度能力。

| 文件 | 职责与导出 |
| --- | --- |
| `DependencyGraph.tsx` | 导出 `DependencyGraph` 组件，并从 `graphLogic` 转导出 `GraphNode` 类型。 |
| `graphLogic.ts` | 导出 `findMissingDependencies`、`topologicalLayers`、`detectCycles`、`MissingDependencyGroup` 类型与 `GraphNode` 类型。 |
| `index.ts` | 公共入口，转导出 `DependencyGraph`、`GraphNode` 及上述逻辑导出。 |
| `graphLogic.test.mjs` | 仅验证 `graphLogic.ts` 纯函数逻辑；按 Node 24 类型剥离方式运行，不涉及组件渲染。 |
| `README.md` | 本文件。 |

## 2. 数据与逻辑契约

| 导出 | 类型/签名 | 语义 |
| --- | --- | --- |
| `findMissingDependencies` | `(nodes: GraphNode[]) => MissingDependencyGroup[]` | 按节点聚合指向不存在节点的 `dependsOn` 依赖，返回缺失依赖分组。 |
| `topologicalLayers` | `(nodes: GraphNode[]) => GraphNode[][]` | 使用 Kahn 入度分层，返回层级数组。缺失依赖不生成假节点、不计入入度；Kahn 结束后仍无法归零的节点（环内节点及受环阻塞节点）追加为最后层级，不丢弃。 |
| `detectCycles` | `(nodes: GraphNode[]) => string[][]` | 使用 Tarjan 强连通分量检测环，返回循环依赖分组的节点 `id` 序列；多节点互相可达的强连通分量与自环均作为循环组返回。组件再把 `id` 映射为展示标题。 |
| `MissingDependencyGroup` | 类型 | 缺失依赖按节点聚合的记录类型。组件读取 `nodeTitle` 与 `missingDependencyIds` 进行计数展示；缺失依赖的 `id` 只用于计数和内部定位，不在界面展示。 |
| `GraphNode` | 类型 | 节点类型；读取约定见下表。 |

| 字段 | 读取与展示 |
| --- | --- |
| `id` | 仅用于建立 `id -> title` 映射、依赖解析、内部算法计算和 React `key`；不写入可见文本、`title`、`aria-label` 等用户可感知位置。 |
| `title` | 卡片与告警的展示标题。为空、缺失或仅空白时补为 `未命名节点`，不回退 `id`。卡片标题按钮文本、标题元素的 `title` 全文属性、依赖标题和告警中的节点标题均按该展示标题读取。 |
| `dependsOn` | 依赖字段只认 `dependsOn`；仅当其为数组时保留其中的字符串项，否则视为无依赖；不识别其他别名字段。 |
| `state` / `status` | 按 `state ?? status` 取值后转字符串并 `trim`；仅 `state` 为 `null`/`undefined` 时回退 `status`。结果用于生成状态徽标文案。 |

`DependencyGraph` 分别调用 `topologicalLayers(nodes)`、`detectCycles(nodes)`、`findMissingDependencies(nodes)`。三者独立计算，环检测与拓扑分层不共享同一次遍历，结果互不替代。

## 3. 展示与样式

根容器固定为 `section`，`aria-label="依赖关系图"`。

### 3.1 空图、告警与无层级提示

- `nodes.length === 0` 时只渲染根容器与空状态：`div`、`role="status"`、`aria-label="空图提示"`，文案固定为 `暂无节点，依赖关系图为空。`；不渲染告警、层级或加载态。
- `detectCycles(nodes)` 非空时，在层级列表之前显示告警条：`role="status"`、`aria-label="循环依赖提示"`，标题为 `循环依赖`，正文格式为 `共 N 组：...`，`N` 为循环分组数量；组内节点标题以 `、` 连接，多组之间以 `；` 连接。分组中的 `id` 在标题映射中不存在时显示 `未知标题`；空标题节点仍按展示标题显示为 `未命名节点`。该告警属于软警告，不抛错、不拒绝渲染，也不阻止层级展示。
- `findMissingDependencies(nodes)` 非空时显示告警条：`role="status"`、`aria-label="缺失依赖提示"`，标题为 `缺失依赖`，正文格式为 `共 N 个节点：...`，`N` 为有缺失依赖的节点分组数量而非缺失边总数；每个节点写作 `{展示标题}（缺 {missingDependencyIds.length} 项）`，多个节点之间以 `；` 连接。
- `layers.length === 0` 时渲染 `role="status"`、`aria-label="层级提示"` 的提示：`当前没有可展示的层级。`

### 3.2 层级与节点卡片

- 按 `topologicalLayers(nodes)` 返回顺序渲染，层号从 1 开始。每层为 `section`、`aria-label="第 N 层"`，标题为 `h4` 文本 `第 N 层`，存在环时末层标题为“循环与受阻步骤”。
- 层级内节点置于 `flex-wrap` 容器中，每个节点渲染为 `article` 卡片；不另设“未完成分层”分组。
- 卡片头部使用可展开的节点标题 `button`（省略与展开规则见 3.4），右侧为状态徽标。卡片正文先显示 `前置步骤`，再以 `ul/li` 列出依赖标题。无法解析的缺失依赖标为“前置步骤缺失”。仅没有依赖时显示 `无`。缺失依赖不在卡片内单独显示数量，只在顶部缺失依赖提示条中按节点汇总。
- 层级与节点不使用 `ol/li` 语义；仅卡片内的依赖标题列表使用 `ul/li`。

### 3.3 状态徽标

对第 2 节规范化后的状态值先精确匹配，再尝试 `toLowerCase()` 匹配：

| 原始状态值 | 显示文案 |
| --- | --- |
| `todo` | 待办 |
| `pending` | 待处理 |
| `queued` | 排队中 |
| `ready` | 就绪 |
| `blocked` | 受阻 |
| `active`、`doing`、`in_progress` | 进行中 |
| `running` | 运行中 |
| `done`、`completed`、`success` | 已完成 |
| `failed` | 失败 |
| `error` | 错误 |
| `cancelled` | 已取消 |
| `archived` | 已归档 |

未命中映射时：空字符串显示 `未知状态`；包含中文字符的未知值原样显示；其他未知值显示 `未知状态`。徽标统一使用灰色背景与深灰文字（`#e5e7eb` / `#374151`），不按状态切换颜色，信息由文字标签承担。

### 3.4 长标题、响应式与交互

- 节点标题按钮默认单行省略：`overflow: hidden`、`text-overflow: ellipsis`、`white-space: nowrap`、`minWidth: 0`；折叠时带 `title` 全文提示。按钮可聚焦并展开全文，展开后完整标题换行显示，不再省略；触摸端与键盘端均可获取全文，不依赖 `title` 悬停。
- 依赖项标题同样单行省略并设置 `title={depTitle}`；卡片、标题与依赖项设置 `minWidth: 0` / `maxWidth: 100%` 等收缩约束。
- 根容器为纵向 flex，设置 `minWidth: 0`、`maxWidth: 100%`、`overflowWrap: anywhere`、`wordBreak: break-word`；层级内使用 `display: flex`、`flexWrap: wrap`、`gap: 8`，卡片使用 `flex: 1 1 220px`。无显式媒体查询，也无内部横向滚动容器。
- 节点标题使用原生 `button`，交互仅依赖原生按钮、文本与列表语义；不设自定义键盘导航或键盘陷阱。

## 4. 来源与落地

仅引用任务书白名单来源，且只借用机制、不复制代码：

| 来源 | 对应落地与边界 |
| --- | --- |
| [依赖管理、循环依赖与硬阻塞/软警告背景](https://fspec.dev/docs/dependencies/) | 检测到环时以软警告呈现，不抛错、不硬阻塞渲染；具体文案与 DOM 为当前实现。 |
| [依赖图探索器的空区域语义与无障碍大纲背景](https://uiready.dev/system-design/dependency-graph-explorer) | 空图只显示缺席文案而非加载态；`section`、`role="status"` 等语义以本组件实现为准。 |
| [依赖图安全遍历、环处理正确性与遍历终止背景](https://ogjs.mizansec.com/blog/safe-traversal-for-dependency-map-evaluation) | 仅作安全遍历与环处理背景；`detectCycles` 的算法选择见第 2 节，不归因于该来源。 |
| [拓扑排序与环残留判定背景](https://www.client-side-form.com/validation-logic-schema-integration/cross-field-dependency-logic/building-a-field-dependency-graph/) | 对应 `topologicalLayers` 的分层实现；残留节点的具体处理为本组件实现。 |
| [Chrome 单行溢出指南（省略号、全文保留与 flex 子项收缩）](https://developer.chrome.com/docs/modern-web-guidance/guides/ui-atoms/single-line-overflow) | 对应单行省略、`title` 全文提示与 flex 子项收缩约束；标题 `button` 展开全文为本组件实现。 |

状态映射、灰色徽标、精确告警文案、DOM 结构、缺失依赖聚合、空标题规则与 `dependsOn` 字段限制均为当前实现约定，不是来源结论。

## 5. 测试、截图与限制

- 工作台在 `src/ui/DeskPanels.tsx` 读取当前目标步骤快照。步骤序号与 `goal_web.py`、`goal_response.py` 一致，从 1 开始。按序号映射 `deps`，使用目标控制台已有状态标签。缺少依赖数组时提示待核对。图只能展示宿主已提供的边。
- 在根目录运行 `node --test src/c-stage/*/*.test.mjs` 验证逻辑与静态渲染，覆盖缺失前置、环和下游、标题隐私。构建后运行 `python3 -B scripts/test-company-desk-browser.py` 验证页面层次、键盘展开和两个视口。可用 GOAL_SCREEN_DIR 指定本地截图目录。
- 原工位截图保留在上游提交 `3c04bde`，当前接入以实际工作台截图为准。
- 未核实与未实测项：白名单来源示例代码的许可证与可复制性未逐项核实，全部只作机制参考；标题按钮在触摸设备与读屏器中的体验、`title` 悬停提示均未逐设备实测；大数据量下的性能与内存表现未实测，不作性能承诺。
