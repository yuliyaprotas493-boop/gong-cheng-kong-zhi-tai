# playwright-web（启用 · Web 真测）

来源：Microsoft Playwright 官方 https://github.com/microsoft/playwright-cli ，Apache-2.0（LICENSE），核验 2026-12-19。
增量：
- 390px 等截图是视口模拟，不等于真机，报告明标档位。
- 固定版本、只用测试 profile，不 attach 日常登录浏览器；`.playwright-cli/` 与 auth.json 入 gitignore。
- allowed-tools 预批准 Bash、run-code 执行页面 JS、cookie/state 导出按高风险审。
