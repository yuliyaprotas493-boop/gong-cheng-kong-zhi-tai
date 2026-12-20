# schemas 字段契约

三份 JSON Schema，Draft 2020-12。用途：让脚本 / CI 校验，让 AI 按结构填，不能随手写散文。

| 文件 | 管什么 | 关键约束 |
|---|---|---|
| `chapter.schema.json` | 一章的结构化摘要 | 章号 ≥1、字数 1800–2400、3–6 个场景；每个场景用 `$defs/scene` 定义六拍（目标/阻力/结果/反应/两难/决定），`决定` 必填 |
| `foreshadow.schema.json` | 一条伏笔 | 编号 `F-001`、类型 短/中/长、状态 未收/已收/已废；`if/then` 强制“已废必须写备注” |
| `character.schema.json` | 人物当前状态 | 位置、目标、资源、关系、伤势、掌握信息、欠债、情绪基线、底线 |

## 怎么用

装了 `jsonschema` 的环境：

```python
import json
from jsonschema import Draft202012Validator

schema = json.load(open("schemas/chapter.schema.json", encoding="utf-8"))
Draft202012Validator(schema).validate(json.load(open("章节摘要.json", encoding="utf-8")))
```

没装也能用：`python evals/run_evals.py` 会对三份文件做结构自检（JSON 可解析、`$defs` 引用闭合、`required` 都在 `properties` 里）。

## 与模板的关系

- `templates/` 是给人填的表单；`schemas/` 是给机器验的契约。字段名两边一致，改一边必须改另一边。
- `scripts/check_foreshadow.py` 按 `foreshadow.schema.json` 的八列做校验，但它读 Markdown 表格，不读 JSON。
- 阈值（1800–2400 字、3–6 场）是默认值；题材或平台有特许，在 `00_企划案.md` 里写明，以作者设定优先。

## 维护

改字段时三处同步：本目录 schema、对应模板、校验脚本；然后跑 `python evals/run_evals.py`。
