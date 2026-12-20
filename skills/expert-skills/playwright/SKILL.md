---
name: expert-playwright
description: Microsoft Playwright 官方单样专家技能。状态：启用。Web 真测/截图回归工作开工前必须调用；真机档位判定同时走 gongbu-real-device。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# Microsoft Playwright 官方（单样技能）

- 状态：启用
- 类别：A 原厂官方
- 来源：https://github.com/microsoft/playwright-cli
- 许可证：Apache-2.0（`LICENSE`，核验 2026-12-19）
- 运行时面：`allowed-tools` 预批准 Bash、`run-code` 执行页面 JS、attach 接登录浏览器、cookie/state 导出敏感；预批准默认不接受、run-code 默认不执行、cookie/state 导出逐项授权，只用测试 profile。
- 必须调用：Web 真测/截图回归工作开工前必须调用；真机档位判定同时走 gongbu-real-device。

## 去重后增量（一句一条，可判定）

- Web 真测增量唯一存放处见细分表工部细分，本项不复述。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| `~/workspace/custom-skills/gongbu-real-device/references/playwright-web.md` | 启用 | Web 真测增量唯一存放处 |

## 去重关系

真测增量唯一存放处为 gongbu-real-device/references/playwright-web.md，本项不复制；390/对照/逐文件验线上引用现行指令。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
