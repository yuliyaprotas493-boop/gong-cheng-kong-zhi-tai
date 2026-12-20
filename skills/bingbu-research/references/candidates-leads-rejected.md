# 候选 / 线索 / 不采纳细分（兵-4 至兵-9）

状态：未生效，与底稿逐项一致，不偷升。本细分不进默认读取、不作顺序补读、不启用其中任何规则；仅在核查触发成立或对账时读。URL 只用底稿已有。

触发分两档，逐项判定「现在可否核查、可否启用」两个不同答案：

- **核查触发**（可读本细分、可定向直核单技能正文/许可证/运行时面，只读）：真实项目需求出现即可；不开付费、不开账号/凭据、不接 MCP、不外送数据。核查结论只供再评，不等于升档或启用。
- **启用/升档触发**（启用规则、升采纳或实际调用）：真实项目需求 + 账号/预算/凭据授权 + 数据外送边界核清 + 刑部另审，四者缺一不议；另须逐文件审技能正文、脚本与 hooks（采纳项正文未逐字审计的保留口径同主文件）。

## 候选 4

### 兵-4 Exa company-research / exa-search / exa-contents —— 候选（A，付费 API）
- 来源：https://github.com/exa-labs/agent-skills ，MIT（底稿直核），Exa 原厂。
- 运行时面：API key + 查询/URL 数据外送至 Exa + 按量付费，功能随套餐。
- 增量：结构化研究输出与引用 grounding；与宿主现有搜索重叠。
- 核查触发：真有 Exa 调研需求时可只读定向直核正文/许可证/运行时面，不开 key、不付费、不外送查询。
- 启用/升档触发：真实需求 + Exa 账号与预算授权 + 外送边界（什么查询可外送）核清 + 刑部另审齐备才议；无授权不采、不预付费。

### 兵-5 Firecrawl firecrawl-deep-research / research-index / developer-index —— 候选（A，付费 API/MCP，镜像仓）
- 来源：https://github.com/firecrawl/skills ，ISC（底稿直核），Firecrawl 原厂；本仓为 distribution catalog 镜像，真源在 firecrawl/cli、firecrawl/firecrawl、firecrawl-workflows（底稿载）。
- 运行时面：CLI + MCP 配置 + API key + 按量计费；抓取内容为外部不可信输入（注入面）。
- 增量：抓取升级阶梯与监控；与现有浏览器能力重叠大。
- 核查触发：真有 Firecrawl 抓取需求时可只读定向直核，且锚真源仓直核、不锚镜像仓；不开 key/MCP、不付费、不外送。
- 启用/升档触发：同兵-4 四件套齐备才议；采纳锚真源仓不锚镜像仓，MCP 默认不开。

### 兵-6 Microsoft cloud-solution-architect —— 候选（A，Azure 绑定）
- 来源：https://github.com/microsoft/skills ，MIT（底稿仓库直核，单技能未逐文件核），Microsoft 原厂。
- 运行时面：文本为主，仓库含 MCP configs；落地指向 Azure 服务（潜在云费用）。
- 增量：Azure 语境模式-支柱对照表，通用增量低。
- 核查触发：真有 Azure 项目时可按项目定向直核单技能（只读，不需账号/预算/凭据）；不进兵部通用指南。
- 启用/升档触发：核查后再评；启用须真实需求 +（涉 MCP/Azure 费用时）账号/预算/凭据授权 + 外送边界核清 + 刑部另审齐备才议。

### 兵-7 AWS agent-toolkit-for-aws（aws-core / 架构选型类）—— 候选（A，AWS 绑定 + MCP 凭据）
- 来源：https://github.com/aws/agent-toolkit-for-aws ，Apache-2.0（底稿检索证据，未直核 LICENSE），AWS 原厂。
- 运行时面：MCP server + AWS 凭据 + API 调用，可真实操作云资源并产生费用。
- 增量：AWS 语境选型指南，平台增量高、通用增量低。
- 核查触发：真有 AWS 项目时可只读定向直核单技能并直核许可证，不接 MCP、不开凭据、不产生费用。
- 启用/升档触发：真实需求 + 凭据/费用授权 + 外送边界核清 + 许可证直核 + 刑部另审齐备才议；兵部通用调研不采。

## 线索 1

### 兵-8 Google google/skills（Cloud Well-Architected 等）—— 线索（A，未核具体技能）
- 来源：https://github.com/google/skills ，Apache-2.0（底稿检索证据，未直核），Google 原厂。
- 未核：具体架构技能正文、单技能许可证、运行时面均未直核；目录庞大，全量加载必爆上下文。
- 核查触发：GCP 项目出现时可定向直核单技能再评（只读，不需账号/预算/凭据）；在此之前不引用其结论、不预装。
- 启用/升档触发：核查后先按候选再评，不直达启用；启用须四件套（真实需求+账号/预算/凭据授权+外送边界+刑部另审）齐备才议。

## 不采纳 1

### 兵-9 Cloudflare cloudflare / agents-sdk —— 不采纳（A 但平台绑定过窄）
- 来源：https://github.com/cloudflare/skills ，Apache-2.0（底稿检索证据，未直核），Cloudflare 原厂。
- 运行时面：远程 MCP + API token 面，个别技能含调用 Cloudflare API 的脚本（底稿检索证据）。
- 理由：Workers/Agents SDK 平台知识对兵部通用调研无增量，本组织当前无 Cloudflare 平台依赖证据。
- 核查/重评触发：Cloudflare 平台项目真出现时可只读定向直核、按候选重评（不需账号/预算/凭据；工部 cloudflare 细分是工部口径，不替代兵部重评）；不预装、不开 token/MCP。
- 启用/升档触发：重评只进候选、不直达启用；其后启用须四件套齐备并另核 token/MCP 授权才议。
