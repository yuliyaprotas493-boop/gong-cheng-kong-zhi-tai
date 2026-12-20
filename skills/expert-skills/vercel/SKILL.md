---
name: expert-vercel
description: Vercel 官方单样专家技能。状态：候选（仓库无 LICENSE 文件未直核，不启用、不进默认读取）。许可证与技能现存状态直核通过后，React/Next/RN 项目相关工作开工前必须调用；直核前不调用。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# Vercel 官方（单样技能）

- 状态：候选（仓库无 LICENSE 文件未直核，不启用、不进默认读取）
- 类别：A·候选 原厂官方
- 来源：https://github.com/vercel-labs/agent-skills
- 许可证：README 与部分 frontmatter 宣称 MIT，但仓库无 LICENSE 文件，未直核·候选（核验 2026-12-19）
- 运行时面：纯文本+脚本，scripts 默认不运行；登录部署、指标采集、搜 token 类行为默认禁用、逐项授权；个别技能运行时拉取外部规则，见增量固定版本口径。
- 必须调用：许可证与技能现存状态直核通过后，React/Next/RN 项目相关工作开工前必须调用；直核前不调用。

## 去重后增量（一句一条，可判定）

- 规则只适用于 React/Next/RN，不套到 Vue 等其他栈。
- 仓库无 LICENSE 文件，引用/复制前直核。
- 运行时拉取的外部规则须固定版本或逐次送审，不绕过版本固定直接生效。
- 部署/token 增量唯一存放处见细分表工部细分，本项不复述。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| `~/workspace/custom-skills/gongbu-build-deploy/references/vercel.md` | 候选 | 唯一存放处；直核通过前不启用 |

## 去重关系

部署/token 增量唯一存放处为 gongbu-build-deploy/references/vercel.md，本项不复制，只指针引用并补 React 系适用范围。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
