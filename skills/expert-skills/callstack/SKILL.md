---
name: expert-callstack
description: Callstack 专家团队单样专家技能。状态：休眠（App/RN 路线未定，不启用、不进默认读取）。绽定 RN 路线后，RN 性能/导航/升级/CI 工作开工前必须调用；定版前不调用。agent-device 产品另见 expert-agent-device。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# Callstack 专家团队（单样技能）

- 状态：休眠（App/RN 路线未定，不启用、不进默认读取）
- 类别：B 专家团队（仓库明标 Callstack-maintained 并链 https://callstack.com ，在 callstackincubator 组织下）
- 来源：https://github.com/callstackincubator/agent-skills
- 许可证：MIT（根目录 `LICENSE`，核验 2026-12-19）
- 运行时面：纯文本+脚本，scripts 默认不运行、启用前逐个审；测试包内含外部 vendored 技能（agent-device、dogfood 等）非 Callstack 本人维护，单独审不整包借。
- 必须调用：绽定 RN 路线后，RN 性能/导航/升级/CI 工作开工前必须调用；定版前不调用。agent-device 产品另见 expert-agent-device。

## 去重后增量（一句一条，可判定）

- vendored 部分单独审来源，不整包借用。
- 导航规则绑定 React Navigation 7 等具体版本，版本不符不套用。
- RN CI artifact 增量唯一存放处见细分表工部细分，本项不复述。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| `~/workspace/custom-skills/gongbu-build-deploy/references/rn-ci-artifact.md` | 休眠 | RN CI 增量唯一存放处 |

## 去重关系

RN CI 增量唯一存放处为 gongbu-build-deploy/references/rn-ci-artifact.md；agent-device 为独立单样技能，不在此复制。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
