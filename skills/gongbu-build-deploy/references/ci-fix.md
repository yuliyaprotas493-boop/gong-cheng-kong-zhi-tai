# ci-fix（启用 · CI 失败时读，借规则）

来源：OpenAI 官方 gh-fix-ci https://github.com/openai/skills/blob/main/skills/.curated/gh-fix-ci/SKILL.md ，Apache-2.0（技能目录 LICENSE.txt）；仓库已 deprecated，只借流程规则、不装为长期依赖，核验 2026-12-19。
运行时面：需 gh 登录（逐项授权）与 Python 脚本（与技能正文同级审）。
增量流程：先读失败检查的日志 → 归纳根因（区分代码问题与已知 main 问题）→ 出修复计划 → 批准后才改。不绕过冻结验证、不改检查文件蒙混过关；改完以自动检查真跑变绿为证据。
