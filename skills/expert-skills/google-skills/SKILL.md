---
name: expert-google-skills
description: Google 官方技能（Firebase/Cloud Run 等）单样专家技能。状态：启用（只限 Google/Firebase 项目）。Google/Firebase 项目相关工作开工前必须调用；非 Google 项目不调用。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# Google 官方技能（Firebase/Cloud Run 等）（单样技能）

- 状态：启用（只限 Google/Firebase 项目）
- 类别：A 原厂官方
- 来源：https://github.com/google/skills
- 许可证：Apache-2.0（根目录 `LICENSE`，核验 2026-12-19）
- 运行时面：firebase-basics 要求 `npx -y firebase-tools@latest` 未固定版本自动下载执行，与固定版本红线冲突；CLI 登录、建项目涉计费、拉 app 配置文件；google-cloud-developer 插件含 Developer Knowledge 远程 MCP，默认不开、接入另审；数据库类插件 MCP 不在本采纳范围。登录、建项目、拉配置文件逐项授权。
- 必须调用：Google/Firebase 项目相关工作开工前必须调用；非 Google 项目不调用。

## 去重后增量（一句一条，可判定）

- Google/Firebase 增量唯一存放处见细分表工部细分，本项不复述。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| `~/workspace/custom-skills/gongbu-build-deploy/references/google-firebase.md` | 启用 | Google/Firebase 增量唯一存放处 |

## 去重关系

增量唯一存放处为 gongbu-build-deploy/references/google-firebase.md，本项不复制；modern-web-guidance 为独立单样技能。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
