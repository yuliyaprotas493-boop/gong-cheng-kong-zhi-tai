---
name: expert-maestro
description: Maestro 原厂工具（非技能）单样专家技能。状态：启用（工具，非技能采纳）。移动 E2E 验证选 Maestro 时开工前必须调用核平台边界。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# Maestro 原厂工具（非技能）（单样技能）

- 状态：启用（工具，非技能采纳）
- 类别：A 原厂工具（明标非技能，不冒充技能采纳）
- 来源：https://github.com/mobile-dev-inc/maestro
- 许可证：Apache-2.0（CLI 与内置 MCP，核验 2026-12-19）；Studio 闭源免费、Cloud 付费
- 运行时面：CLI 与内置 MCP，内置 MCP 默认不开、接入另审；Cloud 付费单独授权；需 Java 17+。
- 必须调用：移动 E2E 验证选 Maestro 时开工前必须调用核平台边界。

## 去重后增量（一句一条，可判定）

- 作工具候选使用，不称技能采纳。
- 平台边界增量唯一存放处见细分表工部细分，本项不复述。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| `~/workspace/custom-skills/gongbu-real-device/references/maestro-mobile.md` | 启用（工具） | Maestro 边界唯一存放处 |

## 去重关系

边界增量唯一存放处为 gongbu-real-device/references/maestro-mobile.md，本项不复制。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
