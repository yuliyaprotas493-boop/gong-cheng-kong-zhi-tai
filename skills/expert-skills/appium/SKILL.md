---
name: expert-appium
description: Appium 官方单样专家技能。状态：启用（iOS/tvOS 真机主路线）。iOS/tvOS 物理真机验证开工前必须调用。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# Appium 官方（单样技能）

- 状态：启用（iOS/tvOS 真机主路线）
- 类别：A 原厂官方
- 来源：https://github.com/appium/skills
- 许可证：Apache-2.0（根目录 `LICENSE`，核验 2026-12-19）
- 运行时面：驱动安装、真机信任与开发者模式、签名与 provisioning、WebDriverAgent 部署；凭据私钥不进 agent 输入，特权、签名与驱动安装变更先批准、逐项授权。
- 必须调用：iOS/tvOS 物理真机验证开工前必须调用。

## 去重后增量（一句一条，可判定）

- iOS 真机增量唯一存放处见细分表工部细分，本项不复述。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| `~/workspace/custom-skills/gongbu-real-device/references/appium-real-ios.md` | 启用 | iOS 真机增量唯一存放处 |

## 去重关系

增量唯一存放处为 gongbu-real-device/references/appium-real-ios.md，本项不复制。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
