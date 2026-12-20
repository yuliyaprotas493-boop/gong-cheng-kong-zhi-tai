# 仓颉优化方案细节：文档预处理与视频多模态（移出主线）

> 主方案的细节文件。两项设计保留但不进主线排期，作为独立仓库/独立 Skill 推进；与主线唯一耦合是 `SourceDocument` 契约（见 `contracts-and-architecture.md`）。主线完成且 single/pack 得到真实用户验证后再启动；在此之前 PDF/扫描件/视频要求用户自备转写文本。移出理由：合计约 14—24 个全职工作日，引入 Docling（GB 级模型）、MinerU、WhisperX、PySceneDetect、VLM 等重依赖，显著抬高普通读者安装门槛，与「降低安装与理解成本」目标冲突。推进前先确认各依赖许可证与本仓 MIT 的兼容性（原方案按 AGPL-3.0 表述已过时），不接受「自定义开源许可证」式含糊表述。

## 1. 文档预处理 Skill（建议名 `content-preprocessor`）

只负责把来源转成高质量、可追溯、可评测的 `SourceDocument`，不提取方法论；可服务仓颉、RAG、研究、写作。名称不用 `pdf-to-markdown`，因范围含文档、网页、字幕、音频、视频。采用有质量探针的可插拔路由器，不押注单一解析器：先低成本解析，质量不足升级 OCR/VLM 或另一后端；以目标用户最常见中文材料的自有 golden set 实测决定默认值，不在代码里宣称某引擎永远最好。

输入路由：

```text
TXT/MD/JSON/CSV      -> 原生确定性解析
HTML/网页快照         -> 正文与 DOM 结构提取
EPUB                 -> 章节/目录原生解析
DOCX/PPTX/XLSX       -> Docling 默认，必要时原生 OOXML fallback
Born-digital PDF     -> Docling fast path -> 质量探针 -> 中文复杂布局不达标时 MinerU hybrid/high
扫描 PDF/图片         -> 语言检测 -> OCR + layout/table -> 质量探针 -> 低置信页升级 VLM 或人工复核
SRT/VTT/字幕 JSON    -> 时间轴解析与重叠/断句修复
音频/视频             -> 转交 media-preprocessor
```

候选角色：Docling 本地多格式、统一结构、OCR/表格/图片/公式、支持 macOS/MPS 与音视频，作默认统一转换器与 IR 参考（中文复杂扫描件仍需本地样本验证，完整模型依赖较重）；MinerU 面向 PDF/Office/图像，中文/扫描件/公式/多栏/跨页表格强，作高精度路由与 A/B 候选（官方性能数字主要来自自身基准，安装模型较重，许可证逐条核对）；Unstructured 元素级分区与语义 chunking 成熟，借鉴 chunking 规则、必要时可选后端。

质量探针（解析后自动检查）：空页率与异常短页；OCR 平均/最低置信度；标题层级连续性；页眉页脚重复率；多栏阅读顺序异常；表格行列一致性；数字/百分比/货币/年份保真；专有名词与用户词表一致性；公式丢失或乱码；图片/图注与正文关联；页码/坐标/来源映射覆盖率；重复块率；Unicode/乱码/不可见字符。`quality.json` 含 status、parser 及版本、页数、text/provenance coverage、OCR 置信度、duplicate_ratio、warnings（页码、代码、建议动作如 reroute）。

解析器基准样本：中文纯文本 PDF、中文双栏论文、扫描书页、复杂表格报告、公式技术资料、DOCX/PPTX/XLSX 各 1 份、低清拍照和倾斜页面；每类人工标注 5—20 页，比较字符准确率、标题/段落/list F1、表格单元格准确率、阅读顺序准确率、公式保留率、provenance 覆盖率、秒/页、内存峰值、磁盘占用、本地安装成功率与许可证适配。

输出契约：`document.json`（机器事实源）、`document.md`（人类审阅）、`quality.json`、`assets/`、`provenance.jsonl`（元素到原始位置映射）、`run.json`（工具/版本/参数/时长/哈希）。验收：常见格式有确定路由；扫描件可 OCR；标题/列表/表格满足 golden set；关键数字和专名抽样校验；每块可定位回来源；低置信不静默当正确；同输入同配置重跑命中缓存；后端切换不影响下游 schema。解析器/模型版本锁定并写入 run，golden set 发现漂移后再升级。

## 2. 视频蒸馏与视觉理解

来源边界：优先用户提供的本地 MP4/MOV/MKV、用户有权访问并明确授权的下载文件、公开且平台/API 明确支持的 URL。「视频号适配」单独做 connector：能通过合法导出/下载获得本地媒体时进入统一管线；需要登录态时只在用户授权浏览器会话中只读获取；平台限制、DRM、验证码或权限不足时明确失败并给替代输入方式；不把绕过访问控制写进核心 Skill。来源 connector 与处理管线分离。

双路管线：媒体探针 ffprobe 分音频轨（VAD + ASR + 词/句时间戳 + 可选说话人分离）与视频轨（场景变化抽帧 + 固定间隔抽帧 → 清晰度/重复帧过滤 → OCR 与视觉变化检测 → VLM 描述高信息帧/短窗口），按时间轴对齐成多模态 `SourceDocument`，附质量报告与人工抽查。不能只看口播，界面/图表/代码/动作/步骤常只在画面。

为什么双路：只固定 10 秒漏快速操作和短暂弹窗；只场景变化漏 PPT 逐项出现、代码滚动、鼠标操作；只云端默认约 1 FPS 成本高且可能漏快速变化。组合场景变化 + 固定间隔 + OCR/感知哈希变化再去重。初始策略（须测试视频调优）：讲座/PPT 场景变化约 2 cuts/minute + 10 秒固定兜底；UI 教程 2—5 秒固定兜底并检测 OCR 与局部区域变化；访谈场景变化为主 + 15—30 秒兜底、重点保留说话人；快速演示低置信片段切 3—10 秒短窗口送 VLM 而非单帧。成本控制：先去重和变化检测，只升级高信息帧，VLM 调用设每分钟上限和预算；不每秒全帧送 VLM。

时间轴表示：每 segment 含 `segment_id`、`start_ms`/`end_ms`、`speaker`、`transcript`、frames（`time_ms`、`asset_ref`、`ocr`、`visual_description`、`confidence`）、`merged_fact`、`provenance`（audio 时间段 + frame 时间点）。

多模态冲突：口播与画面位置不一致标 `audio_visual_conflict`；OCR 与 ASR 专名不同保留两者和置信度、用用户词表/上下文仲裁；画面关键步骤口播未提及记 `visual_only_fact`；口播结论画面无证据记 `audio_only_fact` 不伪造视觉佐证；快速操作无法确认保留低置信、要求短窗口重分析或人工抽查。

验收：句级或词级时间戳；关键帧含场景变化与固定兜底；OCR/视觉描述/ASR 同一时间轴；能识别只存在于画面的关键知识；所有结论可定位回时间点和帧；UI 教程步骤顺序准确；重复帧率和 VLM 调用量可控；视频号来源失败给出明确原因和替代输入方式。

工具候选：Docling 音视频（Whisper 转写、固定/场景抽帧、可选说话人分离、统一表示）可搭本地 MVP；WhisperX 批量 ASR、词级时间戳、VAD、强制对齐、说话人分离（额外模型依赖，说话人分离可能需受许可模型/令牌）作高精度增强；PySceneDetect AdaptiveDetector 只做镜头检测不理解语义；Gemini 原生音视频理解作可选云端 VLM/对照评测（上传涉及成本/隐私/数据治理，默认约 1 FPS 不适合快速 UI 操作），不作唯一路径。
