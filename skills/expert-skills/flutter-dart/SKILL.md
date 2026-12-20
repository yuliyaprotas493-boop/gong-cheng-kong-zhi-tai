---
name: expert-flutter-dart
description: Flutter / Dart 官方单样专家技能。状态：休眠（App 路线未定，不启用、不进默认读取）。绽定 Flutter 路线后，Flutter/Dart 工作开工前必须调用；定版前不调用。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# Flutter / Dart 官方（单样技能）

- 状态：休眠（App 路线未定，不启用、不进默认读取）
- 类别：A 原厂官方
- 来源：https://github.com/flutter/agent-plugins + https://github.com/dart-lang/skills ；文档 https://docs.flutter.dev/ai/tools 、https://docs.flutter.dev/ai/get-started
- 许可证：两仓均为 BSD-3-Clause（根目录 `LICENSE`，核验 2026-12-19）
- 运行时面：插件含 Dart/Flutter MCP server，默认不开、接入另审；集成测试技能改 pubspec、注入 Driver 扩展、引导上传 Firebase Test Lab（上传+付费），上传与付费逐项授权。
- 必须调用：绽定 Flutter 路线后，Flutter/Dart 工作开工前必须调用；定版前不调用。

## 去重后增量（一句一条，可判定）

- 以官方文档当前指向为准，旧名 flutter/skills 不混用。
- 集成测试增量唯一存放处见细分表工部细分，本项不复述。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| `~/workspace/custom-skills/gongbu-real-device/references/flutter-integration.md` | 休眠 | 集成测试增量唯一存放处 |

## 去重关系

集成测试增量唯一存放处为 gongbu-real-device/references/flutter-integration.md，本项不复制。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
