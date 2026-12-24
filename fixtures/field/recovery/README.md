# 工位03：断网、重启、换模型恢复场景夹具

## 虚构声明
本目录全部内容为虚构夹具说明与合成数据。组名、键名、载荷、时序、计数和阈值均为合成，不引用真实对话、真实人名或真实项目名。本目录只用于恢复场景夹具设计与故障注入说明，不修改核心代码和验收标准。

## 规范场景与字段
唯一规范场景ID为 R01–R20，不含其他组ID。R01–R10 位于 recovery-01-10.json，R11–R20 位于 recovery-11-20.json。JSON 字段与结构化夹具一致：id、kind、precondition、fault、expected 数组、forbiddenFakeSuccess 数组、source 数组。kind 取值为 disconnect、restart、model-switch；expected 与 forbiddenFakeSuccess 为字符串数组；source 为白名单依据编号字符串数组且允许多选，R01–R20 全部使用数组类型。

## 分类计数
- disconnect：7 组，R01–R04、R11–R13。
- restart：7 组，R05–R07、R14–R17。
- model-switch：6 组，R08–R10、R18–R20。
- 合计：20 组。

## R编号索引
| id | kind | source | 文件 |
|---|---|---|---|
| R01 | disconnect | ["S1","S4"] | recovery-01-10.json |
| R02 | disconnect | ["S1","S2"] | recovery-01-10.json |
| R03 | disconnect | ["S1","S4"] | recovery-01-10.json |
| R04 | disconnect | ["S1","S3","S4"] | recovery-01-10.json |
| R05 | restart | ["S1","S4"] | recovery-01-10.json |
| R06 | restart | ["S1","S4"] | recovery-01-10.json |
| R07 | restart | ["S1","S2","S4"] | recovery-01-10.json |
| R08 | model-switch | ["S1","S4"] | recovery-01-10.json |
| R09 | model-switch | ["S1","S4"] | recovery-01-10.json |
| R10 | model-switch | ["S1","S3","S4"] | recovery-01-10.json |
| R11 | disconnect | ["S1","S4"] | recovery-11-20.json |
| R12 | disconnect | ["S1","S2"] | recovery-11-20.json |
| R13 | disconnect | ["S1","S4"] | recovery-11-20.json |
| R14 | restart | ["S1","S2","S4"] | recovery-11-20.json |
| R15 | restart | ["S1","S4"] | recovery-11-20.json |
| R16 | restart | ["S1","S2","S4"] | recovery-11-20.json |
| R17 | restart | ["S1","S3","S4"] | recovery-11-20.json |
| R18 | model-switch | ["S1","S3","S4"] | recovery-11-20.json |
| R19 | model-switch | ["S1","S4"] | recovery-11-20.json |
| R20 | model-switch | ["S1","S2","S4"] | recovery-11-20.json |

## 使用边界
- 故障注入前须确认 precondition 中已写明假设、爆炸半径、中止条件与测量方法；缺少任一项不得注入 [S3]。
- 中止条件以 precondition 写明的可测不等式和测量方法为准，达到即停止并执行恢复动作 [S3]。
- 换模型仅作为调用方变化或已定义载荷变化事件使用；模型输出内容、质量、语义一致性和模型间载荷等价关系未核实。
- source 未覆盖的结论记为未核实，不写入 expected 或 forbiddenFakeSuccess。
