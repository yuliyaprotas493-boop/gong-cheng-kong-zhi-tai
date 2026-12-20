# appium-real-ios（启用 · iOS/tvOS 物理真机主路线）

来源：Appium 官方 https://github.com/appium/skills ，Apache-2.0（根目录 LICENSE），核验 2026-12-19。
增量：
- 先过 setup-xcuitest 前置门再进真机配置，doctor 输出为过关证据，不跳步。
- 驱动安装、真机信任与开发者模式、签名与 provisioning、WebDriverAgent 部署逐项走；凭据私钥不进 agent 输入，特权与签名变更先批准。
