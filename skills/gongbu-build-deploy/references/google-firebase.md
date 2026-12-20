# google-firebase（启用 · Google/Firebase 项目）

来源：Google 官方 https://github.com/google/skills ，Apache-2.0（根目录 LICENSE），核验 2026-12-19。
增量：
- 官方 firebase-basics 要求 `npx -y firebase-tools@latest` 未固定版本自动下载执行，与本组织固定版本红线冲突：@latest 用法不采纳，固定版本后才议。
- CLI 登录、建项目（涉计费账户）、拉取 app 配置文件（如 google-services.json）逐项授权。
- 插件形态含 Developer Knowledge 远程 MCP（预授权、需在项目启用该 API）；数据库类插件另带各自 MCP，不在本采纳范围，接入另审。
