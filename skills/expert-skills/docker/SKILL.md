---
name: expert-docker
description: Docker 官方单样专家技能。状态：启用（真用 Docker 时）。项目真用 Docker 的构建/镜像工作开工前必须调用；不用 Docker 不调用。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# Docker 官方（单样技能）

- 状态：启用（真用 Docker 时）
- 类别：A 原厂官方
- 来源：https://github.com/docker/skills
- 许可证：Apache-2.0（根目录 `LICENSE`，核验 2026-12-19）
- 运行时面：插件注册远程 Docker docs MCP server，含 scripts 与多平台 plugin/marketplace 更新通道；远程 docs MCP 默认不开、scripts 默认不运行、更新通道默认关，构建密钥面高风险审。
- 必须调用：项目真用 Docker 的构建/镜像工作开工前必须调用；不用 Docker 不调用。

## 去重后增量（一句一条，可判定）

- Docker 增量唯一存放处见细分表工部细分，本项不复述。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| `~/workspace/custom-skills/gongbu-build-deploy/references/docker.md` | 启用 | Docker 增量唯一存放处 |

## 去重关系

增量唯一存放处为 gongbu-build-deploy/references/docker.md，本项不复制。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
