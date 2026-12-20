---
name: expert-modern-web-guidance
description: modern-web-guidance（Google Chrome）单样专家技能。状态：启用。现代浏览器 API/兼容查证时必须调用（布局/性能/无障碍仅在查现代 API 时），先查入口不凭记忆断言支持度。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# modern-web-guidance（Google Chrome）（单样技能）

- 状态：启用
- 类别：A 原厂官方（Chrome/Edge/Firefox/MDN 共同维护）
- 来源：https://github.com/googlechrome/modern-web-guidance
- 许可证：代码 Apache-2.0（`LICENSE`）、`guides/` 内容 CC-BY-4.0，分开授权（核验 2026-12-19）
- 运行时面：CLI 带匿名遥测（可关），推荐安装带自动更新；装 CLI 时固定版本手动更新、关遥测，自动更新默认关。
- 必须调用：现代浏览器 API/兼容查证时必须调用（布局/性能/无障碍仅在查现代 API 时），先查入口不凭记忆断言支持度。

## 去重后增量（一句一条，可判定）

- 现代浏览器 API 与兼容问题查本入口，不凭模型记忆断言支持度。
- 装其 CLI 时固定版本手动更新、匿名遥测关掉。
- 引用 `guides/` 内容按 CC-BY-4.0 署名，代码与内容授权分开。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| references/cli与署名.md | 启用 | 装 CLI 或引用 guides 时读 |

## 去重关系

与 gongbu 两技能无对应细分；通用 Web 知识正文不抄。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
