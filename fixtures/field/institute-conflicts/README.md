# 06 九机构意见冲突与取舍（D3）

45组：主导角色 R01-R09 各5（机构名未定用角色编号，R09象征建议单独记录、不生成授权）。字段 id/category/input{candidates,candidateSources,conflict,facts,preference,budget}/expected{resolution,rationale,stopCondition,symbolicNote}/forbidden/source。

## 字段对照（正式任务书）
UTF-8 JSONL（09 为 Markdown 表格），每项含稳定 id、category、input、expected、forbidden、source。

## 来源
source 仅允许仓库可复核路径/符号/提交或「待验证」。backend/orca/decision_rooms.py:research/culture/deliberate（接收端按符号核查）；docs/C阶段智能组织开发方案.md 旧检出缺失，相关引用标待验证。research-notes.md 仅为早先调研历史记录，不作正式 source 判据。只用虚构数据，无真实隐私/凭据。

## 自验
在仓库根目录运行 python3 scripts/check_field_cases.py。核对字段、分类与来源符号。用例描述的是预期行为，未执行的操作和界面不得标为已验证。

## 差异清单
早先同主题案例已按正式任务书分类配比与字段校准，旧 .json 已删除，只留本目录 JSONL/表格，不重复保留两套。

接入时将 candidateSources 解释为整题引用集合，不能按候选数组序号归属。R01–R09 是本组的虚构角色标签，与生产机构没有一一映射；R09 只负责文化说明。以代码符号核实接口存在，不据此认定虚构分数有事实来源。I17、I20、I23、I26、I29 已改用业务流程、接口和协议指标，评分依据待验证。
I08、I09、I12、I15 的错误率、完整度、闭合率与共识度使用 0 至 1 的无量纲小数。
