# BOT 工作区与职能保底

沿用 11 个职能、14 个固定席位。每个席位的私有目录按稳定身份分开，临时执行者使用独立的任务目录。进程使用相同系统账户，目录隔离只防工作文件混用，无法代替操作系统沙箱。

在可信宿主把 DATA 换成仓库之外的私有数据目录。与原有资源配置和唤醒器共用该目录。

    python3 backend/orca/model_resources.py --data-dir DATA init-workspaces
    python3 backend/orca/model_resources.py --data-dir DATA status
    python3 backend/orca/model_resources.py --data-dir DATA checkout --seat bing.1 --repo REPO --base FULL_COMMIT

init-workspaces 可重复执行。文本调用按需创建席位目录，临时会话结束清理。checkout 从可信本地仓库建立独立副本并移除远端，保留修改，遇到同席位同仓库同基线的已有副本即停止。只在宿主明确调用时创建完整副本，避免每次派活复制仓库。文本模型不会因此获得本地命令权限。任务工程交付自动在责任席位的临时 Git 工作树复核补丁，退出后回收，不改原仓库。

## 保底与撤权

status 的 coverage 逐职能显示 configured 和 recent。unbound 表示没有符合资金策略的文本线路，unverified 表示有配置但缺近期成功证据，recent_success 表示近 15 分钟内有正式席位成功回执，并通过当前冷却和已关联额度检查。订阅仍要求目标明确授权。历史成功不能证明下一次一定成功。临时工不能充当保底 BOT。

正常 set-bindings 和 set-sources 在组织锁和版本检查下保护最后一条配置及最后一个近期成功席位。换班先绑定备用席位或追加备用线路，确认成功回执后再撤旧配置。紧急撤权可在 set-bindings 指定 --emergency-revoke，输入必须是空列表。无人可用时，目标步骤不领取，不增加派发计数，待已有调度器下次检查。撤权不撤回已发请求。全新安装不生成凭据，需要宿主配置来源。

## 同部门协商

新规划根据频道成员、实际回执、额度池和剩余派发次数选择协商。高强度文本步骤可由同职能两个席位分别提案。两个席位必须在频道内，主线路有近期回执，授权额度池互不重叠。每次协商增加两步，至少保留一次派发余量。两份意见各自通过原审查流程后，责任席位汇总分歧。下游仍引用原步骤。提案摘要覆盖新增步骤，重复读取不会重新扩展。临时池用于并发施工，固定席位数量不会随负载自动增加。
