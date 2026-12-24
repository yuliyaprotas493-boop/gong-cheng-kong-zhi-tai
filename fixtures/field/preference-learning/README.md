# 07 偏好学习与错误学习（D6）

50组：正向/一次性/反转/撤回/跨项目各10。字段 id/category/input{subject,project,events,beforeCorrection,afterCorrection,split,taskFamily}/expected{prediction}/forbidden（禁用来源与错误学习）/source。同任务族只进一侧。

## 字段对照（正式任务书）
UTF-8 JSONL（09 为 Markdown 表格），每项含稳定 id、category、input、expected、forbidden、source。

## 来源
source 仅允许仓库可复核路径/符号/提交或「待验证」。backend/orca/decision_learning.py:corrections/freeze（接收端按符号核查）；backend/orca/company_field.py 旧检出缺失，标待验证。research-notes.md 仅为早先调研历史记录，不作正式 source 判据。只用虚构数据，无真实隐私/凭据。

## 自验
在仓库根目录运行 python3 scripts/check_field_cases.py。核对字段、分类与来源符号。用例描述的是预期行为，未执行的操作和界面不得标为已验证。

## 差异清单
早先同主题案例已按正式任务书分类配比与字段校准，旧 .json 已删除，只留本目录 JSONL/表格，不重复保留两套。
