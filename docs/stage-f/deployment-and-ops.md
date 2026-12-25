# 后端交付候选：安装与运维

这是后端交付候选，不是上线版本，没有合并到 `main`。Stage E / Stage F 的自主智能尚未正式验收。前端不在本包内。

## 安装

```sh
python3 scripts/package_backend_delivery.py
mkdir -p /workspace/stage-f-delivery/verify-install
tar -C /workspace/stage-f-delivery/verify-install -xzf /workspace/stage-f-delivery/gong-cheng-kong-zhi-tai-backend-candidate.tar.gz
cd /workspace/stage-f-delivery/verify-install/gong-cheng-kong-zhi-tai-backend-candidate
```

执行器需要已安装的 `mini-swe-agent==3.1.0`（见包内 `requirements.txt`）。包内不含密钥。

## 启动、停止、状态

- `bin/start.sh`：只监听 `127.0.0.1`，默认端口 `18766`。可用 `PORT` 改端口，用 `CONSOLE_DATA_DIR` 改数据目录。
- `bin/stop.sh`：停止该实例。
- `bin/status.sh`：检查进程，并请求健康检查。

## 备份与恢复

- `bin/backup.sh [目录]`：把数据目录打成 `backup-时间.tar.gz`。
- 先 `bin/stop.sh`，再 `bin/restore.sh <备份文件>`。恢复会先清空当前数据目录。
- 恢复后 `bin/start.sh`，核对目标和回执仍在。

## 8GB 资源

本机按 8GB 内存使用。命令在隔离环境中运行。日志和快照写在数据目录；持续运行时应观察进程内存、数据目录大小、子进程和僵尸进程。

## 回滚与安全边界

- 不修改 `src/`，不合并 `main`，不改 `task/d3-muse-validation` 和 `docs/genorg-product-spec`。
- 正式执行器入口只接受本机回环的模型地址，避免误打到外部计费线路。
- 只读项目挂载默认不开启。只有显式设置 `STAGE_E_PROJECT_RO_DIR` 或配置 `project_ro_dir` 才会只读挂载。
- 回滚：停止服务，用上一份备份恢复数据目录，再启动。
