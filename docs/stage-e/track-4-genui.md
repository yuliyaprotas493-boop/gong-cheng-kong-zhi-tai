# E 阶段第 4 路：生成式前端（GenUI）设计与实现记录

分支：`stage-e/track-4-genui`，基线 `task/d3-muse-validation@7709819`。不改 `main`，不触碰 D 阶段验收文件。
本文是可交叉审查的设计与当前实现状态，区分“已实现并验证”与“待集成”。

## 1. 《种种》GenUI 的核心借鉴点（只借鉴思想，未复制其源码）

只读参考 `/workspace/ref-zhongzhong`（M18 候选），重点读了总纲第七节点名的 `text/expressionIntent.ts`、`text/egiProtocol.ts`、`genui/schema/registry.ts`、`genui/normalizeComposition.ts`、`genui/renderer/index.ts`、`genui/fieldPolicy.ts`、`genui/actions/index.ts`，以及 `genui/projection/project.ts`、`genui/incrementalCompiler.ts`。

| 《种种》的做法 | 本路的继承方式 | 本路的改造 |
|---|---|---|
| 表达意图自主：不设组件数量、出场、布局配额，纯文字也完整 | 能力目录说明（`capabilityCatalogText()`）明确不设配额 | 面向工作现场而非叙事 |
| 同一注册表既供给模型、又用于校验与渲染，不维护第二份说明 | `protocol.ts` 的 `PRIMITIVES` 是唯一目录，目录文本、校验、渲染都读它 | 目录是通用原语，没有“任务卡/审批卡”等业务组件 |
| 宽容规范化：只做确定性、无歧义的搬运，不改语义、不补内容，接不住的交给校验拒绝 | `normalize.ts`：JSON 围栏、类型别名/大小写、节点层参数收进 props、绑定与动作简写、裸文字转 Text；每处修正记入 notes | 规则很少，刻意不引入《种种》后期的大量兼容规则（总纲点名的“兼容膨胀”） |
| 语义投影：封闭词表，不合法带路径和原因拒绝，不猜、不降级 | `validate.ts` 返回 `{path, code, message}` | 增加“事实类属性不得写字面值”的规则 |
| 解析、渲染、行动权限分开；只有用户主动触发、可见、可用的按钮才能派发声明过的动作 | `actions.ts`：`userInitiated`/`visible` 必须为真，动作必须在当前事实给出的动作清单内且可用 | 动作 id 由真实工作状态推导，并映射到既有 `/api/goal-control` 操作，服务端仍按授权与版本裁决 |
| 可写字段必须显式列出（fieldPolicy） | 局部交互只写浏览器局部状态（输入、展开），不产生正式行动 | — |
| 增量编译：按节点身份缓存，复用未变化子树 | `incremental.ts`：按节点 key 对齐前后两棵已解析树，未变化节点保持同一对象引用，React memo 跳过重渲染 | 触发源是工作状态变化，而不是流式输出 |

没有照搬的部分：Vue 渲染、题材/人生/创角合同、Scene/FChart 等绘图编码、旧件兼容层。

## 2. 架构：真实工作状态 → 界面

```
既有 /api/goal-control（list / detail）         ← 唯一事实来源，不新建账本
        │
        ▼
facts.ts  状态投影适配器  → WorkFacts（含 revision、actions[]、中文席位名）
        │
        ├── compose.ts  宿主按事实生成界面声明（origin = state-projection）
        │
        └── 第 1 路内核给出的模型界面声明（origin = model，可选）
                │
                ▼
normalize.ts → validate.ts（同一契约校验两条来源）
                │  模型声明被拒绝 → 回退到状态投影，并在界面说明拒绝原因
                ▼
resolve.ts  解析绑定 / 条件 / Repeat 展开 → 已解析树
                │
                ▼
incremental.ts  与上一棵树按 key 对齐 → 局部更新
                │
                ▼
renderer.tsx  React 通用原语渲染（纯展示 + 局部交互）
                │ 用户点击
                ▼
actions.ts  意图裁决（用户主动、可见、动作存在且可用、写操作需确认）
                │
                ▼
transport.ts  POST /api/goal-control → 重新读取事实 → 重新生成界面
```

结构随现场变化的例子（均由事实决定，不是预置页面切换）：
- 未连接：连接说明 + 真实空状态 + 目标输入（提交不可用并说明原因）。
- 已连接、无目标：目标输入 + “当前没有已登记的目标”。
- 已连接、有目标列表：列出真实目标与“打开现场”。
- 目标现场：有未过期的待决定事项时，“需要你决定”排在步骤之前；步骤之间有依赖时标题为“工作步骤与先后关系”并显示依赖，否则只按顺序显示；只有当前阶段允许时才出现暂停/恢复。

## 3. 前后端 GenUI 协议契约 `stage-e.genui/1`

界面声明（Surface）：

```json
{
  "protocol": "stage-e.genui/1",
  "basedOn": "f0fd439b2",
  "origin": "model",
  "root": {
    "id": "root", "type": "Stack",
    "children": [
      { "id": "t", "type": "Heading", "props": { "text": { "$fact": "goal.title" }, "level": 1 } },
      { "id": "s", "type": "Repeat", "props": { "source": "goal.steps" },
        "item": [ { "id": "x", "type": "Text", "props": { "text": { "$fact": "$item.text" } } } ] },
      { "id": "p", "type": "Button", "props": { "label": "暂停目标" }, "action": { "$action": "goal.pause" } }
    ]
  }
}
```

约定：
1. **事实只读绑定**：`{"$fact":"路径"}`。路径不存在则整份声明被拒绝（`unknown_fact`）；路径存在但值为空时显示“未读到”，不补零。`$item.` 只能在 Repeat 模板中使用。`local.` 指向浏览器局部状态。
2. **事实不得由声明伪造**：模型声明中 `Metric.value`、`Progress.done/total`、`Status.text`、`List.items` 必须绑定事实，写字面值即拒绝（`literal_fact`）。
3. **正式行动只引用宿主给出的动作**：`{"$action":"动作id"}`。动作 id 不在当前事实 `actions` 中时，按钮渲染为不可用并说明“当前工作状态没有这个可执行动作”，不执行。声明本身不携带任何权限。
4. **版本**：`basedOn` 是声明所依据的 `WorkFacts.revision`（由事实内容哈希得到）。不一致时不拒绝，但给出过期提示，并按当前事实重新解析绑定。
5. **封闭词表**：未知原语、未知字段、未知属性、缺少必填属性、超节点数（400）/深度（16）/字符串长度（4000）都带路径拒绝。
6. **原语目录**（21 个）：布局 Stack/Row/Grid/Section/Disclosure；展示 Heading/Text/Field/Metric/Status/Progress/List/Code/Notice/Empty/Divider；重复 Repeat；输入 GoalInput/TextInput/Choice；行动 Button。

事实（WorkFacts）面向其他各路公开的字段：`revision`、`connection`、`intake`、`goals[]`、`goal{title, phase, phaseLabel, steps[], decisions[], dispatchCount, maxDispatches, bounds, acceptance, activity, spend, original}`、`actions[]`、`notices[]`。

动作 id（由事实推导）：`goal.submit`、`goal.open:<goalId>`、`goal.close`、`goal.refresh`、`workspace.refresh`、`goal.pause`、`goal.resume`、`decision.approve:<id>`、`decision.reject:<id>`、`decision.answer:<id>`。
映射到既有操作：暂停/恢复 → `{action:"command", command:"pause|resume <revision>"}`；审批 → `approve|reject <inboxToken> <itemId>`；回答 → `answer <inboxToken> <itemId> <回复>`；提交目标 → `{action:"plan"|"advice", text}`（仅当 list 返回 intake 时可用）。

给第 1 路内核的模型供给：`capabilityCatalogText()` 输出协议说明与目录，内核可直接放入提示；内核输出的声明交给 `buildSurface(facts, declaration, previousTree)`。

## 4. 与既有 UI 规范的兼容与演进

- 底栏恰好五项（总览 / 沟通 / 任务 / 动态 / 更多）不变：本路没有新增入口或别名，也没有修改 `src/main.tsx`、`CompanyDesk`、`App`。
- 独立运行入口为新增的 `stage-e-genui.html` + `vite.stage-e-genui.config.ts`，构建到 `dist-stage-e-genui/`（已加入 .gitignore），不影响既有构建。
- 建议的集成方式（由总负责人决定）：在现有“总览”内按需懒加载 `GenerativeWorkspace`，或在目标工作区中替换目标详情的呈现；SSE 事件到达时调用其刷新，而不是新增轮询（组件默认不轮询，`pollMs=0`）。
- 铁律沿用：开箱空状态、真通才说真通、审批说人话（确认框写清后果）、中文名对人（席位编号不显示）、结果未知不重发（连接中断/超时显示“结果未知，请先刷新核对”）。

## 5. 文件

新增：
- `src/stage-e-genui/protocol.ts` 协议、原语目录、同源目录文本
- `src/stage-e-genui/normalize.ts` 无歧义规范化、按路径补稳定 id
- `src/stage-e-genui/validate.ts` 协议校验器
- `src/stage-e-genui/facts.ts` 状态投影适配器、动作推导
- `src/stage-e-genui/compose.ts` 事实驱动的界面生成
- `src/stage-e-genui/resolve.ts` 绑定解析
- `src/stage-e-genui/incremental.ts` 局部增量对齐
- `src/stage-e-genui/engine.ts` 生成管线与回退
- `src/stage-e-genui/actions.ts` 意图回流裁决与结果翻译
- `src/stage-e-genui/transport.ts` 既有 goal-control 客户端
- `src/stage-e-genui/renderer.tsx`、`GenerativeWorkspace.tsx`、`standalone.tsx`、`genui.css`、`index.ts`
- `stage-e-genui.html`、`vite.stage-e-genui.config.ts`
- `scripts/stage-e-genui-fixture-server.py` 真实 goal_web 测试夹具（复用仓库既有测试夹具账本，不调用模型）
- `scripts/test-stage-e-genui.mjs`、`scripts/test-stage-e-genui-browser.mjs`
- 本文件

修改：`.gitignore`（忽略 `dist-stage-e-genui/`）。

## 6. 验证状态（如实）

已验证：
- `npx tsc --noEmit -p tsconfig.json` 通过；`npm run build`（既有入口）通过；独立页面构建通过。
- `node --test scripts/test-stage-e-genui.mjs`：14/14 通过，其中 4 项对真实 goal_web 服务：读取真实 list/detail 并渲染；错误密钥 403 显示“连接被拒绝”；经意图回流暂停目标，服务端确认且重新读取 phase 为 paused；重放旧版本命令被服务端拒绝；回答真实待处理事项后该事项消失。
- `node scripts/test-stage-e-genui-browser.mjs`：headless Chrome 真实操作独立页面：开箱空状态 → 错误密钥 → 连接 → 打开现场 → 点击暂停并确认（服务端 waiting → paused，页面显示“已暂停”与“已由服务端确认”）→ 填写并提交回复（服务端待处理事项 1 → 0，“需要你决定”消失）。

未验证 / 限制：
- 目标提交（`goal.submit` → plan/advice）没有端到端验证：测试夹具没有开启 intake，界面如实禁用提交。需要在开启 intake 的环境中验证。
- 模型声明通道已实现并用构造的声明测试，但尚未接入第 1 路内核真实输出。
- 审批类待决定事项（approve/reject）的按钮已按既有命令格式实现，但夹具只产生了 question 类事项，未在真实后端点击验证。
- 恢复执行在夹具中因 `canResume=false` 被如实禁用，未验证恢复成功路径。
- 尚未接入 SSE；当前由用户操作后重新读取。
- 后端账本来自仓库既有测试夹具（真实 goal_web 代码、真实存储、无模型调用），不是生产数据。
