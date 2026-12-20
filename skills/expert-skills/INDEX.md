# 专家单样技能总目录（共用目录）

日期：2026-12-19。目录：`~/workspace/custom-skills/expert-skills/`，每专家项目一子目录 `<slug>/SKILL.md`，细分在 `references/` 按需读取。绽原话：「这些也全部搞成单样的技能得了。共用一个目录。」

## 路由与边界

1. 开工先读本 INDEX，按任务栈选一项读其 `SKILL.md`；启用项触发成立时必须调用，休眠/候选/线索触发未到不调用、不进默认读取。细分按主文件表按需读一个。**启用≠生效**：任务书注入另审与通道真测前，启用项亦不得当已生效调用。
2. 与工部两分类技能重叠的增量唯一存放处在 `gongbu-build-deploy/references/`、`gongbu-real-device/references/`，单样技能只指针引用不复制（主文件运行时面默认禁用句为单文件安全登记，不作增量依据）；Emil 正文唯一存放处为本地 `emil-skills/`，只指针引用。
3. **嵌套注册未验证**：`custom-skills/expert-skills/<slug>/SKILL.md` 嵌套结构宿主是否自动注册未验证，不冒充已接通；本 INDEX 是人工/任务书注入的路由入口，任务书须明文指向本 INDEX 与所选技能路径，通道真测加载前不承诺落席。
4. 共用口径（单样技能不复述）：只采 A 原厂官方/B 专家本人或团队，聚合/awesome/市场/复制搬运/第三方蒸馏/资质不明不采纳，星数安装量非资质证据；默认只借规则蒸馏不整包安装，固定版本记来源/许可证/核验日，不自动安装更新；MCP/hooks/LSP/scripts/allowed-tools 同级刑部审，hooks 与轨迹外送默认禁用；登录/token/cookie/付费逐项授权。工部指令已有红线只引用不复述。
5. 状态分布（2026-12-19）：24 项——启用 13、休眠 4、候选 5、线索 2。采纳不改变工部两席候选未上岗；未安装未运行外部技能；不推云端；不改 INSTRUCTION 生效版。生效前置：绽拍板→写入指令/任务书注入另审→通道真测加载→试用验收，缺一不生效。

## 总目录（24 项）

| 技能 | 来源 | 类别 | 状态 | 触发/必须调用 | 细分入口 |
|---|---|---|---|---|---|
| `astral/SKILL.md` | astral-sh/agent-plugins | A 原厂官方 | 休眠 | 定版后 Python 开工前（触发未到不调用；触发成立后必须调用，详见主文件） | references/版本锁定与换链门.md |
| `pydantic/SKILL.md` | pydantic/skills | A·候选 原厂官方 | 候选 | 直核后真用时（触发未到不调用；触发成立后必须调用，详见主文件） | references/logfire-轨迹外送门.md |
| `fastapi/SKILL.md` | fastapi/fastapi 随库技能 | A·候选 原厂官方 | 候选 | 直核后真用时（触发未到不调用；触发成立后必须调用，详见主文件） | references/版本绑定与付费面.md |
| `rust-official/SKILL.md` | Rust API Guidelines 官方 | A 锚定 | 候选 | 拍板后 Rust 开工前（触发未到不调用；触发成立后必须调用，详见主文件） | references/查证入口与严格度.md |
| `tauri/SKILL.md` | Tauri 官方文档（无官方技能） | 线索 | 线索 | 桌面定版后（触发未到不调用；触发成立后必须调用，详见主文件） | references/官方文档锚定.md |
| `anthropic/SKILL.md` | anthropics/skills | A 原厂官方 | 线索 | 建技能/真测套路时（触发未到不调用；触发成立后必须调用，详见主文件） | references/格式与真测参照.md |
| `vercel/SKILL.md` | vercel-labs/agent-skills | A·候选 原厂官方 | 候选 | 直核后 React 系工作前（触发未到不调用；触发成立后必须调用，详见主文件） | gongbu-build-deploy/references/vercel.md |
| `modern-web-guidance/SKILL.md` | googlechrome/modern-web-guidance | A 原厂官方 | 启用 | 浏览器 API/兼容查证时（触发成立必须调用，详见主文件） | references/cli与署名.md |
| `addy-osmani/SKILL.md` | addyosmani 两仓 | B 专家本人 | 启用 | Web 性能量测前（触发成立必须调用，详见主文件） | references/量测口径与mcp隔离.md |
| `anthony-fu/SKILL.md` | antfu/skills | B 专家本人 | 启用 | 借手维护规则前（触发成立必须调用，详见主文件） | references/手维护与生成类.md；gongbu-build-deploy/references/vite-build.md |
| `matt-pocock/SKILL.md` | mattpocock/skills | B 专家本人 | 启用 | 施工自查时（触发成立必须调用，详见主文件） | references/自查边界.md |
| `emil-kowalski/SKILL.md` | emilkowalski/skills+本地副本 | B 专家本人 | 启用 | 动效任务开工前（触发成立必须调用，详见主文件） | references/本地细分指针.md |
| `playwright/SKILL.md` | microsoft/playwright-cli | A 原厂官方 | 启用 | Web 真测前（触发成立必须调用，详见主文件） | gongbu-real-device/references/playwright-web.md |
| `cloudflare/SKILL.md` | cloudflare/skills | A 原厂官方 | 启用 | Workers 工作前（触发成立必须调用，详见主文件） | gongbu-build-deploy/references/cloudflare.md |
| `expo/SKILL.md` | expo/skills | A 原厂官方 | 休眠 | RN 定版后（触发未到不调用；触发成立后必须调用，详见主文件） | gongbu-build-deploy/references/expo-eas.md；gongbu-real-device/references/expo-simulator.md |
| `flutter-dart/SKILL.md` | flutter/agent-plugins+dart-lang/skills | A 原厂官方 | 休眠 | Flutter 定版后（触发未到不调用；触发成立后必须调用，详见主文件） | gongbu-real-device/references/flutter-integration.md |
| `callstack/SKILL.md` | callstackincubator/agent-skills | B 专家团队 | 休眠 | RN 定版后（触发未到不调用；触发成立后必须调用，详见主文件） | gongbu-build-deploy/references/rn-ci-artifact.md |
| `software-mansion/SKILL.md` | software-mansion-labs/skills | B·候选 专家团队 | 候选 | 直核+RN 定版后（触发未到不调用；触发成立后必须调用，详见主文件） | references/同名覆盖与直核门.md |
| `docker/SKILL.md` | docker/skills | A 原厂官方 | 启用 | 真用 Docker 时（触发成立必须调用，详见主文件） | gongbu-build-deploy/references/docker.md |
| `google-skills/SKILL.md` | google/skills | A 原厂官方 | 启用 | Google/Firebase 项目时（触发成立必须调用，详见主文件） | gongbu-build-deploy/references/google-firebase.md |
| `appium/SKILL.md` | appium/skills | A 原厂官方 | 启用 | iOS 真机验证前（触发成立必须调用，详见主文件） | gongbu-real-device/references/appium-real-ios.md |
| `agent-device/SKILL.md` | callstack/agent-device | B 专家团队产品 | 启用 | 真机/模拟器操控前（触发成立必须调用，详见主文件） | gongbu-real-device/references/agent-device.md |
| `maestro/SKILL.md` | mobile-dev-inc/maestro（工具） | A 原厂工具 | 启用 | 选 Maestro 做移动 E2E 时（触发成立必须调用，详见主文件） | gongbu-real-device/references/maestro-mobile.md |
| `openai-gh-fix-ci/SKILL.md` | openai/skills gh-fix-ci（deprecated） | A 原厂官方·借规则 | 启用 | CI 失败修复时（触发成立必须调用，详见主文件） | gongbu-build-deploy/references/ci-fix.md |

不采纳：python-pro、rust-pro 等复制件、聚合/awesome/市场、第三方蒸馏、资质未核第三方一律不建单样技能，只作线索，清单留依据报告。Detox 无原厂技能只锚 Wix 官方文档不建项；原生/PWA/Electron 未查，路线定版后补查。
依据：`~/workspace/frontend-20261218/专家技能.md`、`技能去重.md`、`构建部署技能.md`、`工部两技能.md`（Cloudflare、Expo 许可证经刑部直核升 A）。本目录礼部返工稿，待刑部复核，不自称审查通过；复核闭环前不报完成、不生效。
