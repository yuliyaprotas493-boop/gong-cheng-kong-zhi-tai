---
name: expert-openai-gh-fix-ci
description: OpenAI gh-fix-ci（借规则）单样专家技能。状态：启用（借规则；仓库已 deprecated，不装长期依赖）。CI 检查失败要修时必须调用借其流程规则。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# OpenAI gh-fix-ci（借规则）（单样技能）

- 状态：启用（借规则；仓库已 deprecated，不装长期依赖）
- 类别：A 原厂官方·借规则（仓库 deprecated 明标）
- 来源：https://github.com/openai/skills/blob/main/skills/.curated/gh-fix-ci/SKILL.md
- 许可证：Apache-2.0（技能目录 `LICENSE.txt`，核验 2026-12-19）
- 运行时面：需 gh 登录（逐项授权）与 Python 脚本；只借流程规则，不安装为长期依赖，脚本默认不运行。
- 必须调用：CI 检查失败要修时必须调用借其流程规则。

## 去重后增量（一句一条，可判定）

- 仓库已 deprecated，不装为长期依赖，后续以现行 CI 工具官方文档为准。
- CI 修复流程增量唯一存放处见细分表工部细分，本项不复述。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| `~/workspace/custom-skills/gongbu-build-deploy/references/ci-fix.md` | 启用（借规则） | CI 修复增量唯一存放处 |

## 去重关系

增量唯一存放处为 gongbu-build-deploy/references/ci-fix.md，本项不复制。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
