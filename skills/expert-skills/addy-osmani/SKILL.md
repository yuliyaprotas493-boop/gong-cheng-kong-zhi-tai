---
name: expert-addy-osmani
description: Addy Osmani 本人单样专家技能。状态：启用。Web 性能/质量量测与优化工作开工前必须调用。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# Addy Osmani 本人（单样技能）

- 状态：启用
- 类别：B 专家本人（身份 https://addyosmani.com/bio/ 可核；web-quality 自称 unofficial，不称官方）
- 来源：https://github.com/addyosmani/web-quality-skills 与 https://github.com/addyosmani/agent-skills
- 许可证：两仓均 MIT（`LICENSE`，核验 2026-12-19）
- 运行时面：web-quality 纯文本为主；agent-skills 含 hooks/scripts/agents/commands，browser-testing 依赖 Chrome DevTools MCP；hooks/scripts/agents/commands 默认不启用（scripts 默认不运行、启用前逐个审），MCP 默认隔离 profile、不接日常登录浏览器。
- 必须调用：Web 性能/质量量测与优化工作开工前必须调用。

## 去重后增量（一句一条，可判定）

- CrUX 真实用户数据与实验室数据分开报、不混算。
- 先测后改、改完同条件复测对照，报告给前后量测条件。
- 引用时不称官方（其 web-quality 自称 unofficial）。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| references/量测口径与mcp隔离.md | 启用 | 做量测或接 Chrome DevTools MCP 时读 |

## 去重关系

性能实测与数字条件引用现行指令；新增仅 CrUX/实验室分开与复测顺序。MCP 隔离与 gongbu-real-device 测试 profile 口径一致、不复述正文。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
