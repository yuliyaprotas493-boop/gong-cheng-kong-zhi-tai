# vercel（候选 · 直核前不启用）

来源：Vercel 官方 https://github.com/vercel-labs/agent-skills ；README 宣称 MIT 但仓库无 LICENSE 文件，未直核，核验 2026-12-19。
不启用理由：许可证文件与 vercel-cli-with-tokens 树内现存状态待直核。已知风险面：deploy 脚本打包上传、temporary 无登录部署上传到外部端点；vercel-cli-with-tokens 会在环境变量与 `.env` 中搜 token、改写环境变量、配置域名、涉付费计划变更；vercel-optimize 采集指标——与密钥红线冲突。若将来落席：明文禁用搜 .env，token 只走安全保管注入，temporary 部署默认禁用。
