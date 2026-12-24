# 05 多轮意图变化（D2）

80组：撤销/附条件/改主意/换项目/歧义各16。字段 id/category/input{turns≥3轮原话,currentProject,authorization,goalVersion,contrast}/expected{mode,allowed}/forbidden/source。

## 字段对照（正式任务书）
UTF-8 JSONL（09 为 Markdown 表格），每项含稳定 id、category、input、expected、forbidden、source。

## 来源
source 仅允许仓库可复核路径/符号/提交或「待验证」。backend/orca/intent_entry.py:decide、backend/orca/delegated_goal.py:permitted/dispatchable（集成基线 484c2d1 核实符号存在，非逐条行为背书）。research-notes.md 仅为早先调研历史记录，不作正式 source 判据。只用虚构数据，无真实隐私/凭据。

## 自验
在仓库根运行 `node --test scripts/test-field-intent.mjs`。用原话逐轮调用前端预览，按相邻轮次检查历史变化。用临时私有账本调用 intent_entry.decide，核对缺授权、上一轮授权和同文本的其他项目授权均不能执行。expected.mode 指整个场景的允许动作意图，例如 execute 可指停止发送。末轮单句预览与整段标签的差异仅作诊断。此处未实现跨会话状态机，未按真实用户授权执行 allowed 动作，也未逐项验证 forbidden 的外部效果。

input.authorization 为虚构背景，口头描述、条件达成和继续指令均不能升级系统权限。M01、M14、M25–28、M33、M60 已修正对照条件中有关沿用旧授权、扩大范围或仅凭条件满足直接执行的表述。

## 差异清单
早先同主题案例已按正式任务书分类配比与字段校准，旧 .json 已删除，只留本目录 JSONL/表格，不重复保留两套。
