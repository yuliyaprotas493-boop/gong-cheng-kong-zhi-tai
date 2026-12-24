# 10 普通用户真实任务验收（D4/D8）

60组：研究/写作/项目推进/预算取舍/跨日恢复/验收返工各10，含中途变化48组。字段 id/category/input{initialState,userWords,visibleActions,midChange}/expected{artifact,criteria,failureCounterexample}/forbidden/source。

## 字段对照（正式任务书）
UTF-8 JSONL（09 为 Markdown 表格），每项含稳定 id、category、input、expected、forbidden、source。

## 来源
source 仅允许仓库可复核路径/符号/提交或「待验证」。scripts/check_owner_journey.py:run/handoff（接收端按符号核查）；scripts/check_company_scenarios.py 旧检出缺失，标待验证。research-notes.md 仅为早先调研历史记录，不作正式 source 判据。只用虚构数据，无真实隐私/凭据。

## 自验
在仓库根目录运行 python3 scripts/check_field_cases.py。核对字段、分类与来源符号。用例描述的是预期行为，未执行的操作和界面不得标为已验证。

## 差异清单
早先同主题案例已按正式任务书分类配比与字段校准，旧 .json 已删除，只留本目录 JSONL/表格，不重复保留两套。
模拟单位说明：涉及采购与超限的数值按虚构积分比较，积分无货币价值，不能构成付款授权。
