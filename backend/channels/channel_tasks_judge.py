"""channel_tasks 拆分：Rust 判定 spawn/收敛/批量通道（原样切片）。
LAST_RUST_ERROR 在此定义：四个写入函数（_judge_or_unavailable/
_judge_route_attention/_process_batch_result/_judge_batch）同模块，
channel_tasks shim 以模块 __getattr__ 动态转发，读到的始终是现值。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

import json
import os
import subprocess
import sys
from pathlib import Path

from channel_tasks_rust import (
    _ERROR_TYPES, _RUST_TIMEOUT_SEC, _UNDECODABLE, _RustUnavailable,
    _console_core_bin, _decode,
)

LAST_RUST_ERROR = None


def _rust_subprocess_env():
    """子进程最小 env：纯判定不需要任何 env，只留 PATH。

    父进程密钥类键一律不继承传 Rust（stdin/事实同样不传 secret）。
    """
    path = os.environ.get("PATH")
    return {"PATH": path} if path else {}


def _run_channel_task_rust(case, subcommand="channel-task-check",
                           malformed_as_result=False):
    # malformed_as_result 仅 _judge_batch 回滚路 opt-in：单条结构
    # 畸形 exit 2 的 {code:malformed,error:"输入畸形: <e>"} 还原为
    # 与 batch-check 逐条 malformed 同形的 {status:malformed,
    # error:<e>}（同 check_case Err(e)，仅剥单条信封前缀），交
    # 共用逐条处理收敛，check_case 层畸形异常类型文案与批量路
    # 逐字一致（宣称收窄：信封/编码层如 NaN/孤代理位置偏移
    # 仅异常类型一致、文案可不同，见批量段）；形状不符
    # 照旧抛 unavailable fail-closed。默认 False，单条判定调用方
    # 口径不变（畸形仍抛 unavailable）。
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _RustUnavailable(
            f"binary_missing_or_not_executable: {binp}")
    if not malformed_as_result and _batch_check is not None:
        check = subcommand.removesuffix("-check")
        if check in _BATCH_CHECKS:
            try:
                result = _batch_check.stream_single(
                    binp, check, case, _ERROR_TYPES, _RUST_TIMEOUT_SEC)
            except _batch_check.BatchUnavailable as exc:
                raise _RustUnavailable(str(exc)) from exc
            if result is not None:
                return result
    try:
        proc = subprocess.run(
            [str(binp), subcommand, "--stdin"],
            input=json.dumps({"cases": [case]}, ensure_ascii=False),
            capture_output=True, text=True, timeout=_RUST_TIMEOUT_SEC,
            env=_rust_subprocess_env())
    except subprocess.TimeoutExpired:
        raise _RustUnavailable(f"timeout_{_RUST_TIMEOUT_SEC}s")
    except UnicodeDecodeError as exc:
        raise _RustUnavailable(f"malformed_output: invalid_utf8: {exc}")
    except (OSError, UnicodeEncodeError) as exc:
        raise _RustUnavailable(f"spawn_error: {exc}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise _RustUnavailable(
            f"malformed_output: {(proc.stdout or '').strip()[:200]}")
    if (malformed_as_result and proc.returncode == 2
            and isinstance(doc, dict) and doc.get("ok") is False
            and doc.get("code") == "malformed"
            and isinstance(doc.get("error"), str)
            and doc["error"].startswith("输入畸形: ")):
        return {"status": "malformed",
                "error": doc["error"][len("输入畸形: "):]}
    if (proc.returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != 1):
        raise _RustUnavailable(f"rc={proc.returncode}: {str(doc)[:200]}")
    result = doc["results"][0]
    if (not isinstance(result, dict)
            or result.get("status") not in ("ok", "error")):
        raise _RustUnavailable(f"malformed_result: {str(result)[:200]}")
    if result["status"] == "ok" and "value" not in result:
        raise _RustUnavailable(f"malformed_result: {str(result)[:200]}")
    if result["status"] == "error" and (
            result.get("errorType") not in _ERROR_TYPES
            or not isinstance(result.get("error"), str)):
        raise _RustUnavailable(f"malformed_result: {str(result)[:200]}")
    return result


def _raise_semantic(result):
    """Rust 语义异常按原类型抛出；KeyError 键经 errorKey 还原。"""
    exc_type = _ERROR_TYPES[result["errorType"]]
    if exc_type is KeyError and "errorKey" in result:
        key = _decode(result["errorKey"])
        if key is not _UNDECODABLE:
            raise KeyError(key)
    raise exc_type(result["error"])


def _judge_or_unavailable(case_factory, allowed_values):
    """返回 Rust 判定值（形状逐 kind 白名单校验）；语义异常按原类型
    抛出，通道故障抛 _RustUnavailable（fail-closed，记 LAST_RUST_ERROR）。"""
    global LAST_RUST_ERROR
    try:
        case = case_factory()
    except (RecursionError, ValueError) as exc:
        LAST_RUST_ERROR = f"encode_error: {type(exc).__name__}: {exc}"
        raise _RustUnavailable(
            f"channel task check unavailable: {LAST_RUST_ERROR}")
    try:
        result = _run_channel_task_rust(case)
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        raise _RustUnavailable(
            f"channel task check unavailable: {exc}") from exc
    if result["status"] == "error":
        LAST_RUST_ERROR = None
        _raise_semantic(result)
    value = result["value"]
    if value not in allowed_values or type(value) is bool:
        LAST_RUST_ERROR = f"malformed_result: value {value!r}"[:200]
        raise _RustUnavailable(
            f"channel task check unavailable: {LAST_RUST_ERROR}")
    LAST_RUST_ERROR = None
    return value


def _judge_route_attention(case_factory, validator):
    """Rust 判定 + 形状护栏；语义异常按原类型抛，通道/形状故障抛
    _RustUnavailable（fail-closed，记 LAST_RUST_ERROR）。"""
    global LAST_RUST_ERROR
    try:
        case = case_factory()
    except (RecursionError, ValueError) as exc:
        LAST_RUST_ERROR = f"encode_error: {type(exc).__name__}: {exc}"
        raise _RustUnavailable(
            f"route attention check unavailable: {LAST_RUST_ERROR}")
    try:
        result = _run_channel_task_rust(case, "route-attention-check")
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        raise _RustUnavailable(
            f"route attention check unavailable: {exc}") from exc
    if result["status"] == "error":
        LAST_RUST_ERROR = None
        _raise_semantic(result)
    try:
        value = validator(result["value"])
    except Exception as exc:
        LAST_RUST_ERROR = f"malformed_result: {exc}"[:200]
        raise _RustUnavailable(
            f"route attention check unavailable: {LAST_RUST_ERROR}")
    LAST_RUST_ERROR = None
    return value


# ----------------------------------------------------------------------
# 批量判定通道（加速Rust11，工部施工；GLM 周额度 0% 明标降级零
# 调用）：一次 spawn 处理多条 channel-task/route-attention 判定
# （可混批），替代逐判定 spawn。判定唯一来源仍是 Rust 两判定核
# check_case（batch-check 与单条子命令共用），本段只组批/校验/
# 按序收敛。拒绝口径 fail-closed 不造绿：逐条结构畸形 Rust 回
# status=malformed 只拒绝该条（Python 收敛 unavailable，与单条
# 结构畸形 exit 2 收敛方向等价），不污染同批他条；信封/等长/
# 逐条形状被篡改或二进制故障整批拒绝不部分采信。结果按 specs
# 顺序逐条处理（语义异常按原类型抛、ok 过逐 kind 形状护栏），
# 首错抛出后条不处理，与逐条单判定顺序等价；差异明标：全部
# case 先建后 spawn（后条 case 构建 encode 错先于前条判定语义
# 错抛出，真实面共用同一事实快照同因），unavailable 文案前缀
# 为 batch check。回滚 BATCH_RUST_CHECK=0 降级逐条单 spawn
# （性能降级、判定等价由矩阵守，与 *_RUST_CHECK=0 纯 Python
# 非等价回滚区分明标）：逐条交错——每条 spawn 后立即经与批量
# 共用的逐条处理函数处理再 spawn 下一条，首错（语义/畸形/
# validator/通道）抛出后条不 spawn 不处理，不被后条故障掩盖
# （刑部加速Rust11 条件1 返工）。空 specs/超 512/未知 check/
# case 非 dict 为编程错误，两路同在 spawn 前经共用
# _validate_batch_entries 拒绝（batch_size_out_of_range/
# unknown_batch_check/malformed_case: 条目 case 须为对象，空批
# 不返回 []；case 非 dict 不再走 Rust 条目层/单条 check_case
# 两套文案，零 spawn 同文案同 LAST_RUST_ERROR，刑部复核残余
# 条件返工2）。「逐字一致」宣称收窄为 check_case 层畸形（dict
# case 内未知 kind/缺字段等，同 check_case Err 还原同形）；
# 信封/编码层畸形（case 内 NaN/孤代理值致 JSON 解析/编码位置
# 偏移、set/bytes 值致 TypeError）两路仅异常类型一致
# （_RustUnavailable/TypeError，fail-closed 不造绿），文案与
# LAST_RUST_ERROR 可不同，明标不宣称逐字。单条路径保留作回滚/
# oracle。子进程 env 仅 PATH、stdin 不传 secret（同单条口径）。
# ----------------------------------------------------------------------
_BATCH_CHECKS = {"channel-task": "channel-task-check",
                 "route-attention": "route-attention-check"}
_BATCH_MAX_CASES = 512


def _load_batch_check():
    """按文件路径加载 backend/batch_check.py 共用信封 helper
    （加速Rust12 抽共用，channel/goal/issue 三面同一份信封校验，
    不复制三份）；加载失败返回 None，批量入口 fail-closed、
    单条路径不受影响。"""
    import importlib.util
    name = "console_batch_check"
    mod = sys.modules.get(name)
    if mod is not None:
        return mod
    try:
        path = Path(__file__).resolve().parents[1] / "batch_check.py"
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        sys.modules.pop(name, None)
        return None


_batch_check = _load_batch_check()


def _batch_disabled():
    """批量回滚开关动态读 env；=0 时逐条单 spawn 性能降级明标。"""
    if _batch_check is not None:
        return _batch_check.batch_disabled()
    return os.environ.get("BATCH_RUST_CHECK", "").strip() == "0"


def _validate_batch_result(result):
    """逐条 result 形状校验；形状错整批拒绝（假结果不部分采信）。
    信封逻辑唯一来源 backend/batch_check.py（加速Rust12 抽共用，
    文案与加速Rust11 逐字同），本面只传允许的语义异常类型集。"""
    if _batch_check is None:
        raise _RustUnavailable("batch_helper_missing")
    try:
        return _batch_check.validate_result(result, _ERROR_TYPES)
    except _batch_check.BatchUnavailable as exc:
        raise _RustUnavailable(str(exc)) from exc


def _validate_batch_entries(entries):
    """编程错误先行拒绝（批量/回滚两路共用同一口径）：空批或超
    上限、未知 check、case 非 dict 均抛 _RustUnavailable，
    不 spawn。case 非 dict 用原 batch.rs 条目层文案
    malformed_case: 条目 case 须为对象（经 _judge_batch 包装
    后与原批量路逐字同、LAST_RUST_ERROR 同），回滚路不再落到
    单条 check_case 的 case.kind 文案。未知 check 先于 case
    形状扫（保留既有优先序）。生产工厂恒返回 dict，此档为
    编程错误 fail-closed，不造绿不落盘。实现唯一来源
    backend/batch_check.py（加速Rust12 抽共用）；helper 缺失且
    BATCH_RUST_CHECK=0 回滚时本地同口径校验（加速Rust12刑部
    条件1全量自查：原实现回滚判据前先经本函数抛
    batch_helper_missing，应急回滚同样失效），文案/优先序与
    helper 逐字同；helper 缺失未设回滚仍 batch_helper_missing
    整批 fail-closed。"""
    if _batch_check is None:
        if not _batch_disabled():
            raise _RustUnavailable("batch_helper_missing")
        if not entries or len(entries) > 512:
            raise _RustUnavailable(
                f"batch_size_out_of_range: {len(entries)}")
        for check, _case in entries:
            if check not in _BATCH_CHECKS:
                raise _RustUnavailable(f"unknown_batch_check: {check}")
        for _check, case in entries:
            if not isinstance(case, dict):
                raise _RustUnavailable(
                    "malformed_case: 条目 case 须为对象")
        return
    try:
        _batch_check.validate_entries(entries, _BATCH_CHECKS)
    except _batch_check.BatchUnavailable as exc:
        raise _RustUnavailable(str(exc)) from exc


def _run_batch_rust(entries):
    """一次 spawn 批量判定：entries=[(check, case)]，返回等长同序
    results（逐条形状已校验）。信封/通道故障抛 _RustUnavailable
    整批拒绝；逐条 malformed 原样返回由调用方按序收敛。实现
    唯一来源 backend/batch_check.py（加速Rust12 抽共用，env
    仅 PATH、文案逐字同加速Rust11）。"""
    if _batch_check is None:
        raise _RustUnavailable("batch_helper_missing")
    try:
        return _batch_check.run_batch(
            _console_core_bin(), entries, _BATCH_CHECKS, _ERROR_TYPES,
            _RUST_TIMEOUT_SEC)
    except _batch_check.BatchUnavailable as exc:
        raise _RustUnavailable(str(exc)) from exc


def _process_batch_result(validator, result):
    """逐条结果处理（批量/回滚共用同一函数，防两份逻辑漂移）：
    malformed 收敛 _RustUnavailable、语义 error 按原类型抛、ok 过
    逐 kind validator 返回校验后 value；首错抛出，后条不处理。"""
    global LAST_RUST_ERROR
    if result["status"] == "malformed":
        LAST_RUST_ERROR = f"malformed_case: {result['error']}"[:200]
        raise _RustUnavailable(
            f"batch check unavailable: {LAST_RUST_ERROR}")
    if result["status"] == "error":
        LAST_RUST_ERROR = None
        _raise_semantic(result)
    try:
        return validator(result["value"])
    except Exception as exc:
        LAST_RUST_ERROR = f"malformed_result: {exc}"[:200]
        raise _RustUnavailable(
            f"batch check unavailable: {LAST_RUST_ERROR}")


def _judge_batch(specs):
    """批量判定入口：specs=[(check, case_factory, validator)]，
    返回与 specs 等长同序的校验后 value 列表。语义异常按原类型
    抛、逐条 malformed/通道故障抛 _RustUnavailable（fail-closed，
    记 LAST_RUST_ERROR），首错抛出后条不处理。空 specs/超上限/
    未知 check/case 非 dict 两路同在 spawn 前同文案拒绝零
    spawn。BATCH_RUST_CHECK=0 时逐条
    交错走原单条子命令（性能降级明标）：每条 spawn 后立即经
    _process_batch_result 处理再 spawn 下一条，处理序与批量路
    及逐条单判定等价，后条故障不掩盖前条首错。"""
    global LAST_RUST_ERROR
    entries = []
    for check, case_factory, _validator in specs:
        try:
            entries.append((check, case_factory()))
        except (RecursionError, ValueError) as exc:
            LAST_RUST_ERROR = f"encode_error: {type(exc).__name__}: {exc}"
            raise _RustUnavailable(
                f"batch check unavailable: {LAST_RUST_ERROR}")
    try:
        _validate_batch_entries(entries)
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        raise _RustUnavailable(
            f"batch check unavailable: {exc}") from exc
    values = []
    if _batch_disabled():
        for (_check, _factory, validator), (check, case) in zip(
                specs, entries):
            try:
                result = _run_channel_task_rust(
                    case, _BATCH_CHECKS[check],
                    malformed_as_result=True)
            except _RustUnavailable as exc:
                LAST_RUST_ERROR = str(exc)
                raise _RustUnavailable(
                    f"batch check unavailable: {exc}") from exc
            values.append(_process_batch_result(validator, result))
    else:
        try:
            results = _run_batch_rust(entries)
        except _RustUnavailable as exc:
            LAST_RUST_ERROR = str(exc)
            raise _RustUnavailable(
                f"batch check unavailable: {exc}") from exc
        for (_check, _factory, validator), result in zip(specs, results):
            values.append(_process_batch_result(validator, result))
    LAST_RUST_ERROR = None
    return values
