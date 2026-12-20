# shadcn（候选 · 许可证未直核，不启用）

来源：A 类候选，shadcn/ui 项目官方技能，官方文档 https://ui.shadcn.com/docs/changelog/2026-03-cli-v4 明示 `skills add shadcn/ui`，技能在项目仓库 `skills/shadcn/`（另有 migrate-radix-to-base）。许可证二手索引称 MIT，文件路径未直核·候选，核验 2026-12-19。
增量（直核后才议启用）：
- 运行时面：加载时即动态执行 `npx shadcn@latest info --json` 类命令（刑部 2026-12-19 外部抽查多源一致），另有 allowed-tools 预批准 `shadcn@latest` 类 CLI 与脚本；CLI 会从 registry 拉组件源码进项目并可能覆盖已有文件——启用前须剥离/固定加载时动态命令与版本，逐项授权，未授权不加载、不执行，不照抄 `@latest`。
- 只适用于真用 shadcn/ui 且有 components.json 的项目；先读项目配置与已装组件，不凭记忆套用；Radix 与 Base UI 两套底座分清，不混用。
- 本地已有 `~/workspace/custom-skills/shadcn-layouts/` 作者资质未核，不作专家技能依据，与本候选无关。
