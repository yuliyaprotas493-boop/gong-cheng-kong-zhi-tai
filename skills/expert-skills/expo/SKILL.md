---
name: expert-expo
description: Expo 官方单样专家技能。状态：休眠（App 路线未定，不启用、不进默认读取）。绽定 Expo/RN 路线后，Expo 构建/上架/模拟器工作开工前必须调用；定版前不调用。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# Expo 官方（单样技能）

- 状态：休眠（App 路线未定，不启用、不进默认读取）
- 类别：A 原厂官方（许可证经刑部直核升 A，覆盖专家技能.md 候选标注）
- 来源：https://github.com/expo/skills ；文档 https://docs.expo.dev/skills/
- 许可证：MIT（根目录 `LICENSE`，刑部直核，2026-12-19）
- 运行时面：插件注册 Expo MCP Server 与 EAS 登录面，两者默认不开、接入另审；eas-hosting 涉 secrets/域名，eas-app-stores 涉商店凭据与对外提交，EAS 付费与上架逐项授权。
- 必须调用：绽定 Expo/RN 路线后，Expo 构建/上架/模拟器工作开工前必须调用；定版前不调用。

## 去重后增量（一句一条，可判定）

- 与 SDK 版本绑定，升级同步核技能版本。
- EAS/模拟器增量唯一存放处见细分表工部细分，本项不复述。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| `~/workspace/custom-skills/gongbu-build-deploy/references/expo-eas.md` | 休眠 | EAS 增量唯一存放处 |
| `~/workspace/custom-skills/gongbu-real-device/references/expo-simulator.md` | 休眠 | 模拟器增量唯一存放处 |

## 去重关系

EAS/模拟器增量唯一存放处为工部两技能对应细分，本项不复制。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
