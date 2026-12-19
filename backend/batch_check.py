"""批量判定信封共用 helper（加速Rust12，工部施工；GLM 周额度 0%
明标降级零调用）。

console-core batch-check 的 Python 侧信封逻辑唯一来源：条目先行
校验（空批/超 512/未知 check/case 非 dict，spawn 前拒绝）、一次
spawn、信封/等长/逐条形状校验（篡改整批 fail-closed 不部分
采信）、子进程 env 仅 PATH。channel_tasks（加速Rust11 原逻辑
迁入本文件，文案逐字保留）/ goal_contract / issue_event 三面
共用本 helper，不复制三份信封校验；各面只保留自己的逐 kind
validator、语义异常映射与 fail-closed 收敛模式（bool 返回
False / validate 与 raise 件抛 unavailable 等），判定本身仍
唯一来源 Rust 各判定核 check_case，单条子命令保留作回滚/
oracle。stdin 不传 secret：事实由各面薄壳提取（issue_event 的
verify/HMAC/secret 永不入此通道，policy 只取既有两字段）。

本模块由各面按文件路径加载（backend/batch_check.py），不依赖
sys.path 布局；加载失败时各面批量入口 fail-closed、单条路径
不受影响（见各面 _load_batch_check），但 BATCH_RUST_CHECK=0
应急回滚三面均直读 env 不依赖本 helper（goal/issue/channel
同型 _batch_disabled，加速Rust12刑部条件1返工），helper 缺失
时仍逐条单 spawn 等价回滚，未设回滚才整批 fail-closed。
"""
import json
import os
import subprocess

MAX_BATCH_CASES = 512


class BatchUnavailable(Exception):
    """信封/通道故障：整批拒绝，调用方按本面模式 fail-closed 收敛。"""


def batch_disabled():
    """批量回滚开关动态读 env（免重启）；BATCH_RUST_CHECK=0 时
    各面逐条单 spawn（性能降级明标，判定等价由矩阵守，与
    *_RUST_CHECK=0 纯 Python 非等价回滚区分）。"""
    return os.environ.get("BATCH_RUST_CHECK", "").strip() == "0"


def subprocess_env():
    """子进程最小 env：纯判定不需要任何 env，只留 PATH。

    父进程密钥类键（CONSOLE_EVENT_SECRET/LINEAR_EVENT_SECRET
    等）一律不继承传 Rust（stdin/事实同样不传 secret）。
    """
    path = os.environ.get("PATH")
    return {"PATH": path} if path else {}


def validate_entries(entries, allowed_checks):
    """编程错误先行拒绝（批量/回滚两路共用同一口径）：空批或超
    上限、未知 check、case 非 dict 均抛 BatchUnavailable，
    不 spawn。case 非 dict 用 batch.rs 条目层文案
    malformed_case: 条目 case 须为对象。未知 check 先于 case
    形状扫（保留加速Rust11 优先序）。生产工厂恒返回 dict，
    此档为编程错误 fail-closed，不造绿不落盘。"""
    if not entries or len(entries) > MAX_BATCH_CASES:
        raise BatchUnavailable(
            f"batch_size_out_of_range: {len(entries)}")
    for check, _case in entries:
        if check not in allowed_checks:
            raise BatchUnavailable(f"unknown_batch_check: {check}")
    for _check, case in entries:
        if not isinstance(case, dict):
            raise BatchUnavailable("malformed_case: 条目 case 须为对象")


def validate_result(result, error_types):
    """逐条 result 形状校验；形状错整批拒绝（假结果不部分采信）。
    error_types 为本面允许的语义异常类型名集合。"""
    if not isinstance(result, dict):
        raise BatchUnavailable(f"malformed_result: {str(result)[:200]}")
    status = result.get("status")
    if status == "ok":
        if "value" not in result:
            raise BatchUnavailable(
                f"malformed_result: {str(result)[:200]}")
    elif status == "error":
        if (result.get("errorType") not in error_types
                or not isinstance(result.get("error"), str)):
            raise BatchUnavailable(
                f"malformed_result: {str(result)[:200]}")
    elif status == "malformed":
        if not isinstance(result.get("error"), str):
            raise BatchUnavailable(
                f"malformed_result: {str(result)[:200]}")
    else:
        raise BatchUnavailable(f"malformed_result: {str(result)[:200]}")
    return result


def run_batch(bin_path, entries, allowed_checks, error_types,
              timeout_sec):
    """一次 spawn 批量判定：entries=[(check, case)]，返回等长同序
    results（逐条形状已校验）。信封/通道故障抛 BatchUnavailable
    整批拒绝；逐条 malformed 原样返回由调用方按序收敛。"""
    validate_entries(entries, allowed_checks)
    if not bin_path.is_file() or not os.access(bin_path, os.X_OK):
        raise BatchUnavailable(
            f"binary_missing_or_not_executable: {bin_path}")
    payload = {"cases": [{"check": check, "case": case}
                         for check, case in entries]}
    try:
        proc = subprocess.run(
            [str(bin_path), "batch-check", "--stdin"],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True, text=True, timeout=timeout_sec,
            env=subprocess_env())
    except subprocess.TimeoutExpired:
        raise BatchUnavailable(f"timeout_{timeout_sec}s")
    except UnicodeDecodeError as exc:
        raise BatchUnavailable(f"malformed_output: invalid_utf8: {exc}")
    except (OSError, UnicodeEncodeError) as exc:
        raise BatchUnavailable(f"spawn_error: {exc}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise BatchUnavailable(
            f"malformed_output: {(proc.stdout or '').strip()[:200]}")
    if (proc.returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != len(entries)):
        raise BatchUnavailable(f"rc={proc.returncode}: {str(doc)[:200]}")
    return [validate_result(r, error_types) for r in doc["results"]]
