---
name: expert-pydantic
description: Pydantic（含 Logfire）单样专家技能。状态：候选（许可证未直核，不启用、不进默认读取）。许可证直核通过且项目真用 Pydantic/Logfire 时，相关工作开工前必须调用；直核前不调用。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# Pydantic（含 Logfire）（单样技能）

- 状态：候选（许可证未直核，不启用、不进默认读取）
- 类别：A·候选 原厂官方
- 来源：https://github.com/pydantic/skills ；官方文章 https://pydantic.dev/articles/pydantic-ai-logfire-claude-code-skills
- 许可证：未直核·候选（安装/落席前直核仓库许可证文件，核验 2026-12-19）
- 运行时面：插件含 Logfire MCP server、把 agent 活动轨迹外送 Logfire 的 exporter hooks、登录向导需 token；hooks 与轨迹外送默认禁用、Logfire MCP 默认不开，启用须单独授权；登录 token 逐项授权；Logfire 为付费面。
- 必须调用：许可证直核通过且项目真用 Pydantic/Logfire 时，相关工作开工前必须调用；直核前不调用。

## 去重后增量（一句一条，可判定）

- Logfire exporter hooks 默认禁用，轨迹外送启用须单独授权。
- Logfire 付费面引导不等于开通或花钱授权（引用现行红线，不复述）。
- 许可证未直核前不落席、不复制其正文。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| references/logfire-轨迹外送门.md | 候选 | 直核通过且真用 Logfire 时再读 |

## 去重关系

与 gongbu 两技能无对应细分；付费红线只引用现行指令。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
