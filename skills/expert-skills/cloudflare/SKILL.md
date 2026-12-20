---
name: expert-cloudflare
description: Cloudflare 官方单样专家技能。状态：启用（只限 Workers 项目）。Workers 项目的构建/部署/配置工作开工前必须调用；不用 Cloudflare 的项目不调用、不装。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# Cloudflare 官方（单样技能）

- 状态：启用（只限 Workers 项目）
- 类别：A 原厂官方（许可证经刑部直核升 A，覆盖专家技能.md 候选标注）
- 来源：https://github.com/cloudflare/skills
- 许可证：Apache-2.0（根目录 `LICENSE`，刑部直核，2026-12-19）
- 运行时面：插件注册远程 MCP（全 API 面：可部署、改 DNS、删资源），OAuth/token 面；远程 MCP 默认不开、接入另审，OAuth/token 逐项授权。
- 必须调用：Workers 项目的构建/部署/配置工作开工前必须调用；不用 Cloudflare 的项目不调用、不装。

## 去重后增量（一句一条，可判定）

- Workers 增量唯一存放处见细分表工部细分，本项不复述。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| `~/workspace/custom-skills/gongbu-build-deploy/references/cloudflare.md` | 启用 | Workers 增量唯一存放处 |

## 去重关系

增量唯一存放处为 gongbu-build-deploy/references/cloudflare.md，本项不复制。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
