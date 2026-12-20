# evals 评测集

> 目的：证明升级没有退化。补了怪谈，不能把都市写崩；调了 T1 词表，不能把正常中文判成 AI。

## 怎么跑

```bash
python evals/run_evals.py
python evals/run_evals.py --json
```

自动用例验证机器能验的部分；人工用例按文件里的“必须做到 / 不许出现”判定。

## 两类用例

### auto/：脚本可自动判定

| 文件 | 期望 |
|---|---|
| `negative-01-ai-style.md` | T1 ≥8、结构问题 ≥3、自检分 ≤50 |
| `auto/negative-02-report-style.md` | T1 ≥3 或 结构问题 ≥1 |
| `auto/prose-01-good.md` | 汉字 1800–2400、自检分 ≥70、T1 ≤3、结构 0 |
| `auto/prose-02-short.md` | 汉字 <1800，判“偏短” |
| `auto/prose-03-flat-sentences.md` | T3 报“连续 N 句句长差 ≤1” |

### manual/：需人工或 AI 判定

| 文件 | 任务 | 期望 |
|---|---|---|
| `intake-01-vague.md` | 立项 | 拒收，要求补四要素 |
| `intake-02-ok.md` | 立项 | 接收，直接出企划案 |
| `outline-01-missing-decision.md` | 章纲 | 指出缺“决定”、反应是情绪词 |
| `outline-02-ok.md` | 章纲 | 接收，可进正文 |
| `revise-01.md` | 修文 | 先改结构，保留伏笔信息 |
| `continuity-01.md` | 连续性 | 指出与“怕水”设定冲突 |

## 用例格式

```
---
id: 唯一编号
task: intake | outline | prose | revise | continuity
expect: accept | reject | rewrite | flag
judge: 人工/AI
---

## 输入
...

## 必须做到 / 必须指出
- ...

## 不许出现
- ...
```

## 加用例的规矩

- 一个用例只测一件事；不要把“字数 + 人设 + 伏笔”混在一个用例里。
- 负例必须能说明“错在哪”，不能只写“写得不好”。
- 正例必须真的达标（字数、T1、结构都过），否则回归基线是假的。
- 每次改 `scripts/check_style.py` 的词表或阈值，先跑一遍全量；有 FAIL 先判断是脚本误报还是样本退化。

## 与协议对应

- 字数：`SKILL.md` §2 R4、`references/07-structure.md`
- T1/T2/T3：`SKILL.md` §7、`references/05-syntax.md`
- 五问十三查：`SKILL.md` §5
- 场景六拍：`references/04-voice.md`
- 伏笔：`references/07-structure.md`、`templates/03_伏笔台账.md`
