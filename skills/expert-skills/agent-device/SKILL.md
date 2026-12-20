---
name: expert-agent-device
description: agent-device（Callstack 产品）单样专家技能。状态：启用（待真测）。iOS/Android 真机或模拟器操控验证开工前必须调用；工具/MCP 落席前真测。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# agent-device（Callstack 产品）（单样技能）

- 状态：启用（待真测）
- 类别：B 专家团队产品（README 明标 Made at Callstack）
- 来源：https://github.com/callstack/agent-device
- 许可证：MIT（根目录 `LICENSE`，核验 2026-12-19）
- 运行时面：CLI 与内置 MCP server 操控设备，内置 MCP 默认不开、落席前真测另审；云设备（DeviceRouter/设备云）为付费面默认不开；本地需 Xcode/ADB 等平台权限逐项授权；固定版本不用 nightly/@latest。
- 必须调用：iOS/Android 真机或模拟器操控验证开工前必须调用；工具/MCP 落席前真测。

## 去重后增量（一句一条，可判定）

- 设备操控增量唯一存放处见细分表工部细分，本项不复述。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| `~/workspace/custom-skills/gongbu-real-device/references/agent-device.md` | 启用（待真测） | 设备操控增量唯一存放处 |

## 去重关系

增量唯一存放处为 gongbu-real-device/references/agent-device.md；Callstack 技能包为独立单样技能（休眠），不在此复制。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
