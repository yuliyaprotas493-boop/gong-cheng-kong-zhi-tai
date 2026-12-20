---
name: expert-astral
description: Astral（uv/ruff/ty）单样专家技能。状态：休眠（Python 工具链定版前不启用、不进默认读取）。绽定版 Python 工具链后，Python 项目开工前必须调用；定版前不调用、不擅自定版。只含去重后增量，通用已知不写；细分按需读取，休眠/候选/线索不进默认读取。
---

# Astral（uv/ruff/ty）（单样技能）

- 状态：休眠（Python 工具链定版前不启用、不进默认读取）
- 类别：A 原厂官方
- 来源：https://github.com/astral-sh/agent-plugins
- 许可证：Apache-2.0 或 MIT 双选（`LICENSE-APACHE`/`LICENSE-MIT`，核验 2026-12-19）
- 运行时面：插件含 ty 语言服务器（LSP），靠 `uvx ty@latest`；LSP/插件默认不启用，落席前同级审查并真测加载。
- 必须调用：绽定版 Python 工具链后，Python 项目开工前必须调用；定版前不调用、不擅自定版。

## 去重后增量（一句一条，可判定）

- ty 版本以项目锁文件为准，不用 `uvx ty@latest` 漂移版。
- 已有 Poetry/PDM 项目不中途换链，换链须单独拍板。
- 工具链定版前本技能只作休眠登记，不作选型依据冒充已定版。

## 细分表（按需读取）

| 细分 | 状态 | 何时读 |
|---|---|---|
| references/版本锁定与换链门.md | 休眠 | 定版触发后再读 |

## 去重关系

与 gongbu-build-deploy 无对应细分，不重复；通用命令不写。 已在工部指令里的红线只引用不复述；生效前置与共用口径见 `../INDEX.md`。未安装、未运行外部技能。
