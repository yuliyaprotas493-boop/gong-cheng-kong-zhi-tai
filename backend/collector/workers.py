#!/usr/bin/env python3
"""派活登记工具: 谁真在干活, 登记了 collector 才算数 (干活显示单链)。

collector.py 的 muse 源只认 backend/data/workers-live.json 里未结束且心跳
10 分钟内的登记为 running; 报告落盘只是活动证据, 不算人数。派活方负责 (优先用自动档, 不靠记性; 2026-12-19 干活零人急修):
  外部 CLI 执行者 (首选, 一条命令包全程):
         workers.py run --id <路id> --name <中文名> --fn <部门> --task <任务> -- <命令...>
         登记→子进程存活期间自动心跳→子进程退出自动 finish (记 exitCode),
         退出码透传。心跳绑子进程真存活, 进程死心跳即停, 不无条件续命;
         --max-hours 默认 12 与守护对齐, 到顶停心跳留过期明标不 kill
         子进程; 信号第一次转发、第二次升级 SIGKILL。
  已有进程在跑 (派活方手里有执行进程 pid):
         workers.py register --id ... --name ... --fn ... --task ... --watch-pid <pid>
         另起守护进程: 被看 pid 活着 (含 /proc 启动时刻防 pid 复用) 才心跳,
         pid 死自动 finish (finishReason=watch-pid-exit); 守护上限默认 12 小时,
         到顶停心跳留过期明标, 不冒充还在干。手动 finish 会带停守护。
  无进程句柄 (如 Muse 原生子代理): 开工第一条命令 register, 干活中
         heartbeat (至少每 10 分钟), 收工 finish; 任务书必须写明登记命令
         (scripts/gate-dispatch.py 机械核验, 缺登记行拦截派活)。
  同 id 重登记 = 新一代接管 (genToken 必换): 旧 run/旧守护凭旧令牌的
         心跳与 finish 一律无效, 不误杀新登记; 杀守护先验 guardianStart
         启动时刻, 防 pid 复用误杀无辜 (2026-12-19 刑部条件3/4 返工)。
  查看   workers.py list
登记表路径默认 backend/data/workers-live.json, 环境变量 WORKERS_LIVE 可覆盖。
开路即入账 (稳定收口19): register/run 登记成功后自动经
scripts/execution_loop.py ensure-worker 正规机制确保承诺账本有绑定该
登记id的承诺 (幂等, 已有不重复建; 新建阻塞明标「开路自动入账, 待
prepare 双过/独审, 勿重复派发」, 不造在跑/完成不绕闸门)。入账失败
大声警告 (stderr+返回值 ledger 字段) 但登记本身不失败——人真在干
必须先看得见, 欠账靠警告+reconcile 登记无账点名追, 不因账本故障
把在干的人藏起来。开关 WORKERS_AUTO_LEDGER=0 关 (selftest/隔离);
账本路径 WORKERS_LEDGER 或 CONSOLE_COMMITMENTS 可覆 (默认
backend/data/commitments.json); 登记表为隔离路径且未显式指定账本
时不写真账本 (明标跳过, 防自测污染); 补登已交付双条件
(backfill- 前缀+标记) 跳过入账明标, 单条件照入防洗白。
写入走文件锁 + 原子替换, 多路并发登记不互相覆盖。--selftest 用临时文件
验证 register→heartbeat→finish 后 collector 口径的 running 变化, 不动真登记表;
--selftest-guard 另测 run 包装与 watch-pid 守护的心跳前进/进程死停心跳。
"""
import argparse, fcntl, json, os, secrets, signal, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT = HERE.parent / "data" / "workers-live.json"
DEFAULT_LEDGER = HERE.parent / "data" / "commitments.json"
EXECUTION_LOOP = HERE.parent.parent / "scripts" / "execution_loop.py"
HEARTBEAT_TTL_SEC = 600  # 与 collector.muse_sessions 的 10 分钟口径一致


def registry_path():
    return Path(os.environ.get("WORKERS_LIVE", DEFAULT))


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _load(path):
    if not path.exists():
        return {"workers": []}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and isinstance(doc.get("workers"), list):
            return doc
        raise ValueError("登记表形状不对 (缺 workers 列表)")
    except Exception as e:
        # 损坏不许静默吞掉再被下一次写入覆盖: 先备份原文件留证, 大声报,
        # 再以空表继续 (登记真源丢了要看得见, 不能装没人登记)。
        bak = path.with_name(path.name + ".corrupt-" +
                             time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
        try:
            bak.write_bytes(path.read_bytes())
            where = str(bak)
        except OSError:
            where = "(备份失败)"
        print(f"workers.py 警告: 登记表损坏 ({e}), 原文件已备份到 {where}, "
              f"本次以空表继续", file=sys.stderr)
        return {"workers": []}


def _mutate(path, fn):
    """持锁读-改-原子写, 返回 fn(doc) 的返回值。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        doc = _load(path)
        result = fn(doc)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
        return result


def _find(doc, wid):
    for w in doc["workers"]:
        if w.get("id") == wid:
            return w
    return None


def _auto_ledger_enabled():
    return os.environ.get("WORKERS_AUTO_LEDGER", "1").strip().lower() \
        not in ("0", "false", "off", "no", "")


def _ledger_path():
    raw = os.environ.get("WORKERS_LEDGER") or \
        os.environ.get("CONSOLE_COMMITMENTS")
    return Path(raw).expanduser() if raw else DEFAULT_LEDGER, bool(raw)


def ensure_ledger(path, wid, name, fn, task, seat=0):
    """开路即入账: 登记成功后经 execution_loop ensure-worker 正规
    机制确保账本有绑定承诺。永不抛错拖垮登记 (权衡: 人真在干先
    看得见), 但失败/跳过一律明标返回 dict + stderr 大声警告,
    不静默; reconcile 登记无账仍会点名追欠账。"""
    if not _auto_ledger_enabled():
        return {"ok": False, "skipped": True,
                "reason": "WORKERS_AUTO_LEDGER=0 已关开路自动入账"
                          "（selftest/隔离口径）"}
    if str(wid).startswith("backfill-") and (
            str(name or "").startswith("补登已交付")
            or str(task or "").startswith("补登已交付")):
        return {"ok": True, "skipped": True,
                "reason": "补登已交付双条件登记跳过自动入账"
                          "（活动证据补登，非新活开路）"}
    ledger, explicit = _ledger_path()
    if not explicit and Path(path).resolve() != DEFAULT.resolve():
        msg = ("登记表为隔离路径且未显式指定账本"
               "（WORKERS_LEDGER/CONSOLE_COMMITMENTS），"
               "跳过开路自动入账不写真账本")
        print(f"workers.py 警告: {msg}（登记 {wid}）", file=sys.stderr)
        return {"ok": False, "skipped": True, "reason": msg}
    if not EXECUTION_LOOP.is_file():
        msg = f"开路自动入账失败: 找不到 {EXECUTION_LOOP}，登记 {wid} 无账"
        print(f"workers.py 警告: {msg}，须人工补账", file=sys.stderr)
        return {"ok": False, "skipped": False, "error": msg}
    try:
        proc = subprocess.run(
            [sys.executable, str(EXECUTION_LOOP),
             "--ledger", str(ledger), "ensure-worker",
             "--worker-id", str(wid), "--name", str(name or ""),
             "--fn", str(fn or ""), "--task", str(task or ""),
             "--seat", str(seat or 0)],
            capture_output=True, text=True, timeout=20)
    except Exception as e:
        msg = f"开路自动入账失败: {e}，登记 {wid} 无账"
        print(f"workers.py 警告: {msg}，须人工补账", file=sys.stderr)
        return {"ok": False, "skipped": False, "error": msg}
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-500:]
        msg = (f"开路自动入账失败 (execution_loop exit "
               f"{proc.returncode}): {tail}，登记 {wid} 无账")
        print(f"workers.py 警告: {msg}，须人工补账", file=sys.stderr)
        return {"ok": False, "skipped": False, "error": msg}
    try:
        out = json.loads(proc.stdout)
    except Exception as e:
        msg = f"开路自动入账回执不可解析 ({e})，登记 {wid} 账本状态未知"
        print(f"workers.py 警告: {msg}，须人工核账", file=sys.stderr)
        return {"ok": False, "skipped": False, "error": msg}
    out = {"ok": True, "skipped": False, **out}
    if out.get("warning"):
        print(f"workers.py 警告: {out['warning']}", file=sys.stderr)
    return out



def register(path, wid, name, fn, task, model="Muse", seat=0, cwd="",
             heartbeat_mode="manual", watch_pid=None):
    def apply(doc):
        w = _find(doc, wid)
        if w is None:
            w = {"id": wid, "startedAt": now_iso()}
            doc["workers"].append(w)
        # 重登记同一路 = 新一代接管: startedAt 保留首次, 但代次令牌每次
        # 必换 (刑部条件3: 同 id 被新路接管后, 旧 run/旧守护凭旧令牌
        # 心跳/finish 一律无效, 不许误杀新登记); 旧守护/收工痕迹清掉。
        w.update({"name": name, "fn": fn, "task": task, "model": model,
                  "seat": seat, "cwd": cwd, "heartbeatAt": now_iso(),
                  "heartbeatMode": heartbeat_mode,
                  "genToken": secrets.token_hex(8)})
        if watch_pid:
            w["watchPid"] = watch_pid
        else:
            w.pop("watchPid", None)
        for k in ("finishedAt", "finishReason", "exitCode", "guardianPid",
                  "guardianStart", "heartbeatStoppedAt",
                  "heartbeatStoppedReason"):
            w.pop(k, None)
        return dict(w)
    w = _mutate(path, apply)
    # 开路即入账在登记落盘后跑; ledger 只进返回值不进登记表
    # (登记表形状/collector 口径不变), 失败警告不拖垮登记。
    w["ledger"] = ensure_ledger(path, wid, name, fn, task, seat)
    return w


def heartbeat(path, wid, token=None):
    """token 给了就必须与登记代次一致 (run/守护内部用): 同 id 已被新路
    接管时旧路心跳直接拒绝, 不给新登记续命。手动 heartbeat 不带 token。"""
    def apply(doc):
        w = _find(doc, wid)
        if w is None:
            raise SystemExit(f"未登记的 id: {wid} (先 register)")
        if token is not None and w.get("genToken") != token:
            raise SystemExit(f"id {wid} 已被新一代接管, 旧代次心跳无效")
        if w.get("finishedAt"):
            raise SystemExit(f"已结束的 id: {wid} (重新开工请 register)")
        w["heartbeatAt"] = now_iso()
        return dict(w)
    return _mutate(path, apply)


def finish(path, wid, reason=None, exit_code=None, token=None):
    """token 给了且与登记代次不一致 = 已被接管, 不 finish 新登记, 返回
    None (刑部条件3)。手动 finish 不带 token, 照常收工。"""
    state = {}

    def apply(doc):
        w = _find(doc, wid)
        if w is None:
            raise SystemExit(f"未登记的 id: {wid}")
        if token is not None and w.get("genToken") != token:
            state["taken_over"] = True
            return None
        w["finishedAt"] = now_iso()
        if reason:
            w["finishReason"] = reason
        if exit_code is not None:
            w["exitCode"] = exit_code
        return dict(w)
    w = _mutate(path, apply)
    if state.get("taken_over"):
        return None
    # 手动收工带停守护, 防守护残留; 守护自己收工时 guardianPid==本进程,
    # 不自杀。杀守护前必须验 /proc 启动时刻与登记时一致 (刑部条件3:
    # guardianPid 被无关进程复用时 SIGTERM 会误杀无辜); 没记启动时刻的
    # 旧登记不杀——守护靠代次令牌核对自行退场, 不靠这一刀。
    gpid = w.get("guardianPid")
    gstart = w.get("guardianStart")
    if gpid and gpid != os.getpid() and gstart \
            and pid_alive(gpid, gstart):
        try:
            os.kill(gpid, signal.SIGTERM)
        except OSError:
            pass
    return w


# ---- 自动心跳: 心跳必须绑真实存活信号, 进程死心跳停, 不无条件续命 ----

def proc_starttime(pid):
    """Linux /proc/<pid>/stat 第 22 字段 (启动时刻), 防 pid 复用冒充存活。"""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        return stat.rsplit(")", 1)[1].split()[19]  # state 起第 3 字段, starttime 第 22
    except Exception:
        return None


def pid_alive(pid, starttime=None):
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # 进程在, 只是没权限发信号
    except OSError:
        return False
    # 僵尸进程 kill(pid,0) 仍成功, 但它已经死了, 不许算存活。
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        if stat.rsplit(")", 1)[1].split()[0] == "Z":
            return False
    except Exception:
        pass
    if starttime is not None:
        cur = proc_starttime(pid)
        if cur is not None and cur != str(starttime):
            return False  # pid 已被别的进程复用
    return True


def _entry(path, wid):
    return _find(_load(path), wid)


def _guardian_loop(path, wid, watch_pid, watch_start, interval, max_sec,
                   token=None):
    """守护主体 (独立进程跑): 被看进程活着才心跳, 死了自动 finish 后退出;
    登记已被手动 finish/删除/新一代接管则直接退出不复活不误杀 (代次令牌
    核对, 刑部条件3——重登记清 guardianPid 后旧守护醒来见 None 也不许
    继续); 超上限停心跳 (留过期明标)。"""
    def set_guardian(doc):
        w = _find(doc, wid)
        if w is not None and not w.get("finishedAt") \
                and (token is None or w.get("genToken") == token):
            w["guardianPid"] = os.getpid()
            # 记启动时刻: 之后谁要杀守护先验这个, 防 pid 复用误杀无辜。
            w["guardianStart"] = proc_starttime(os.getpid())
    try:
        _mutate(path, set_guardian)
    except Exception:
        return
    deadline = time.time() + max_sec
    while time.time() < deadline:
        time.sleep(interval)
        w = _entry(path, wid)
        if w is None or w.get("finishedAt"):
            return  # 已收工/已删, 不复活
        if token is not None and w.get("genToken") != token:
            return  # 已被新一代接管, 旧守护退场, 不心跳不 finish 新登记
        if w.get("guardianPid") not in (None, os.getpid()):
            return  # 已被新守护接管, 旧守护退场防双心跳
        if not pid_alive(watch_pid, watch_start):
            try:
                finish(path, wid, reason="watch-pid-exit", token=token)
            except SystemExit:
                pass
            return
        try:
            heartbeat(path, wid, token=token)
        except SystemExit:
            return
    # 到顶: 不 finish (不知道真干完没), 停心跳让它过期明标, 不冒充在干。


def register_watch(path, wid, name, fn, task, watch_pid, model="Muse",
                   seat=0, cwd="", interval=60, max_hours=12):
    """登记 + 起守护进程盯 watch_pid。被看进程不在直接报错, 不登记假人。"""
    if not pid_alive(watch_pid):
        raise SystemExit(f"watch-pid {watch_pid} 不存在或已死, 不登记 (不造假人数)")
    if not hasattr(os, "fork"):
        raise SystemExit("本平台无 fork, watch-pid 守护不可用; 请用 run 包装或手动 heartbeat")
    old = _entry(path, wid)
    # 停旧守护同样验启动时刻 (刑部条件3); 没记启动时刻不杀, 旧守护靠
    # 代次令牌在下一轮自检时退场 (register 换令牌)。
    if old and old.get("guardianPid") and old.get("guardianStart") \
            and pid_alive(old["guardianPid"], old["guardianStart"]):
        try:
            os.kill(old["guardianPid"], signal.SIGTERM)
        except OSError:
            pass
    w = register(path, wid, name, fn, task, model, seat, cwd,
                 heartbeat_mode="watch-pid", watch_pid=watch_pid)
    ledger_info = w.get("ledger")
    token = w.get("genToken")
    watch_start = proc_starttime(watch_pid)
    interval = max(1.0, float(interval))
    pid = os.fork()
    if pid == 0:  # 守护子进程: 脱离终端, 不占派活方会话
        try:
            os.setsid()
            devnull = os.open(os.devnull, os.O_RDWR)
            os.dup2(devnull, 0); os.dup2(devnull, 1); os.dup2(devnull, 2)
            _guardian_loop(path, wid, watch_pid, watch_start, interval,
                           max_hours * 3600, token=token)
        finally:
            os._exit(0)
    # 等守护把 guardianPid 写回登记表, 回执里带真 pid (最多等 2 秒)。
    for _ in range(40):
        cur = _entry(path, wid)
        if cur and cur.get("guardianPid"):
            cur["ledger"] = ledger_info
            return cur
        time.sleep(0.05)
    w["guardianPid"] = pid
    return w


def run_wrapped(path, wid, name, fn, task, cmd, model="Muse", seat=0,
                cwd="", interval=60, max_hours=12):
    """一条命令包全程: register→子进程存活期间心跳→退出 finish, 透传退出码。
    心跳/finish 带代次令牌: 同 id 被新路接管后旧 run 不续命、不误 finish
    新登记 (刑部条件3)。心跳上限 --max-hours 默认 12 小时与守护对齐
    (刑部条件4): 子进程挂死/超长到顶停心跳、登记留 heartbeatStopped
    明标并自然过期, 不 kill 子进程冒充干完 (等它真退出再 finish);
    派活方信号第一次转发子进程, 第二次升级 SIGKILL, 不无限等。"""
    if not cmd:
        raise SystemExit("run 缺命令: workers.py run --id ... -- <命令...>")
    if not max_hours or float(max_hours) <= 0:
        raise SystemExit("--max-hours 必须为正数 (默认 12)")
    w = register(path, wid, name, fn, task, model, seat, cwd,
                 heartbeat_mode="run")
    # run 返回值是子进程退出码, 入账结果走 stderr 明标不污染 stdout。
    print(f"workers.py run: 开路自动入账 {json.dumps(w.get('ledger'), ensure_ascii=False)}",
          file=sys.stderr)
    token = w.get("genToken")
    try:
        proc = subprocess.Popen(cmd, cwd=cwd or None)
    except OSError as e:
        finish(path, wid, reason="spawn-failed", exit_code=127, token=token)
        print(f"workers.py run: 命令起不来 ({e}), 已登记并收工标记 spawn-failed",
              file=sys.stderr)
        return 127
    # 派活方收到 SIGINT/SIGTERM 时转发给子进程, 等它真退出再 finish,
    # 不留假在干; 子进程无视信号时第二次信号升级 SIGKILL (明示口径)。
    forwarded = []

    def forward(signum, _frame):
        forwarded.append(signum)
        try:
            if len(forwarded) >= 2:
                proc.kill()
            else:
                proc.send_signal(signum)
        except OSError:
            pass
    old_handlers = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            old_handlers[sig] = signal.signal(sig, forward)
        except (ValueError, OSError):
            pass
    interval = max(1.0, float(interval))
    deadline = time.time() + float(max_hours) * 3600
    next_hb = time.time() + interval
    hb_live = True   # 代次被接管/已收工后不再尝试心跳
    capped = False   # 到顶停心跳已明标
    try:
        while proc.poll() is None:
            time.sleep(0.2)
            now = time.time()
            if hb_live and not capped and now >= deadline:
                capped = True

                def mark(doc):
                    e = _find(doc, wid)
                    if e is not None and e.get("genToken") == token \
                            and not e.get("finishedAt"):
                        e["heartbeatStoppedAt"] = now_iso()
                        e["heartbeatStoppedReason"] = "run-max-hours"
                try:
                    _mutate(path, mark)
                except Exception:
                    pass
                print(f"workers.py run: 已达 --max-hours={max_hours} 上限, "
                      "停心跳留过期明标 (不 kill 子进程, 等真退出)",
                      file=sys.stderr)
            if hb_live and not capped and now >= next_hb \
                    and proc.poll() is None:
                try:
                    heartbeat(path, wid, token=token)
                except SystemExit:
                    hb_live = False  # 已被接管/外部 finish, 不复活
                next_hb = time.time() + interval
    finally:
        for sig, h in old_handlers.items():
            try:
                signal.signal(sig, h)
            except (ValueError, OSError):
                pass
    rc = proc.returncode
    finish(path, wid, reason="run-exit", exit_code=rc, token=token)
    return rc if rc >= 0 else 128 + (-rc)


def status_of(w, now=None):
    if w.get("finishedAt"):
        return "finished"
    hb = w.get("heartbeatAt") or w.get("startedAt") or ""
    try:
        hb_ms = time.mktime(time.strptime(hb, "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
    except Exception:
        return "expired"
    return "running" if (now or time.time()) - hb_ms <= HEARTBEAT_TTL_SEC else "expired"


def selftest():
    """隔离自测: 临时登记表 + 空工作区, 核 collector 口径 running 变化。
    本段关开路自动入账 (隔离口径), 入账机制另由 selftest_ledger
    用临时账本真测。"""
    os.environ["WORKERS_AUTO_LEDGER"] = "0"
    with tempfile.TemporaryDirectory() as td:
        reg = Path(td) / "workers-live.json"
        os.environ["WORKERS_LIVE"] = str(reg)
        os.environ["MUSE_WORKSPACE"] = td  # 空目录, 无落盘活动干扰
        sys.path.insert(0, str(HERE))
        import collector

        def running_ids():
            sessions, _ = collector.muse_sessions()
            return [s["sessionId"] for s in sessions if s["state"] == "running"]

        assert running_ids() == [], "空登记表不应有 running"
        register(reg, "selftest", "自测路", "工部", "登记工具自测")
        assert running_ids() == ["muse:selftest"], running_ids()
        heartbeat(reg, "selftest")
        assert running_ids() == ["muse:selftest"]
        # 心跳过期 (改旧 11 分钟) -> 不再算 running
        doc = _load(reg)
        doc["workers"][0]["heartbeatAt"] = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 660))
        reg.write_text(json.dumps(doc), encoding="utf-8")
        assert running_ids() == [], "心跳过期不应算 running"
        heartbeat(reg, "selftest")  # 心跳续上恢复
        assert running_ids() == ["muse:selftest"]
        finish(reg, "selftest")
        assert running_ids() == [], "已结束不应算 running"
        w = _load(reg)["workers"][0]
        assert w["finishedAt"] and status_of(w) == "finished"
        # 登记表损坏: 必须备份原文件, 不许静默吞掉
        reg.write_text("{坏掉的json", encoding="utf-8")
        assert _load(reg) == {"workers": []}
        baks = list(Path(td).glob("workers-live.json.corrupt-*"))
        assert len(baks) == 1 and "坏掉" in baks[0].read_text(encoding="utf-8"), baks
    print("workers.py selftest OK: register→running, 心跳过期→不算, heartbeat→恢复, finish→不算")
    return selftest_ledger()


def selftest_ledger():
    """开路即入账隔离自测 (临时登记表+临时账本, 不动真账本):
    新登记自动入账/重复不重复/已有承诺不重复/刑部换门下/
    关开关不入账/入账失败大声警告登记不失败/补登双条件跳过/
    隔离登记表未指定账本不写真账本。"""
    import contextlib, io
    saved = {k: os.environ.get(k) for k in
             ("WORKERS_AUTO_LEDGER", "WORKERS_LEDGER",
              "CONSOLE_COMMITMENTS")}
    try:
        with tempfile.TemporaryDirectory() as td:
            reg = Path(td) / "workers-live.json"
            ledger = Path(td) / "commitments.json"
            os.environ["WORKERS_AUTO_LEDGER"] = "1"
            os.environ["WORKERS_LEDGER"] = str(ledger)
            os.environ.pop("CONSOLE_COMMITMENTS", None)

            def items():
                if not ledger.exists():
                    return []
                return json.loads(ledger.read_text(
                    encoding="utf-8"))["commitments"]

            w = register(reg, "auto-a", "自动甲路", "工部", "自动入账自测")
            assert w["ledger"]["created"] and \
                w["ledger"]["commitment_id"] == "AUTO-auto-a", w
            it = items()
            assert len(it) == 1 and it[0]["状态"] == "阻塞" \
                and it[0]["登记id"] == "auto-a" \
                and it[0]["开路自动入账"] is True \
                and "勿重复派发" in it[0]["阻塞原因"] \
                and "非新增授权" in it[0]["授权来源"] \
                and it[0]["审查席"] == "刑部", it
            assert "ledger" not in _entry(reg, "auto-a"), \
                "ledger 字段不许进登记表污染形状"
            w = register(reg, "auto-a", "自动甲路", "工部", "自动入账自测")
            assert not w["ledger"]["created"] and len(items()) == 1 \
                and "warning" not in w["ledger"], w
            # 稳定收口20 条件1: 同 id 换 fn/task 重登记不静默绑旧承诺,
            # warning 进返回值且走 stderr 大声警告, 不新建。
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                w = register(reg, "auto-a", "换活路", "刑部", "换了新活")
            assert not w["ledger"]["created"] and len(items()) == 1 \
                and "旧快照「工部」vs 本次「刑部」" \
                in w["ledger"].get("warning", "") \
                and "换登记id" in w["ledger"]["warning"], w
            assert "警告" in buf.getvalue() \
                and "旧快照" in buf.getvalue(), buf.getvalue()
            # 已有承诺绑定该登记id: 先关开关登记, 再经 execution_loop
            # 正规 add 入账绑定, 开开关重登记不重复建。
            os.environ["WORKERS_AUTO_LEDGER"] = "0"
            w = register(reg, "auto-b", "已有乙路", "工部", "已有承诺自测")
            assert w["ledger"]["skipped"] and len(items()) == 1, w
            proc = subprocess.run(
                [sys.executable, str(EXECUTION_LOOP),
                 "--ledger", str(ledger), "add", "--id", "MANUAL-B",
                 "--goal", "已有承诺", "--auth", "自测授权",
                 "--root", "根 v1", "--scope", "只动自测",
                 "--budget", "订阅内", "--acceptance", "自测过",
                 "--owner", "工部一席", "--reviewer", "刑部",
                 "--status", "阻塞", "--next", "勿重复派发",
                 "--patrol", "2099-01-01T00:00:00+08:00",
                 "--worker-id", "auto-b"],
                capture_output=True, text=True, timeout=20)
            assert proc.returncode == 0, proc.stderr
            os.environ["WORKERS_AUTO_LEDGER"] = "1"
            w = register(reg, "auto-b", "已有乙路", "工部", "已有承诺自测")
            assert not w["ledger"]["created"] and \
                w["ledger"]["commitment_id"] == "MANUAL-B" \
                and len(items()) == 2, w
            w = register(reg, "auto-c", "审查丙路", "刑部", "审查入账自测")
            assert w["ledger"]["created"] and \
                w["ledger"]["reviewer"] == "门下", w
            # 关开关不入账
            os.environ["WORKERS_AUTO_LEDGER"] = "0"
            w = register(reg, "auto-d", "关开关路", "工部", "关开关自测")
            assert w["ledger"]["skipped"] and \
                all(i["登记id"] != "auto-d" for i in items()), w
            os.environ["WORKERS_AUTO_LEDGER"] = "1"
            # 入账失败: 账本路径是目录, 登记不失败但大声警告+字段明标
            os.environ["WORKERS_LEDGER"] = td
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                w = register(reg, "auto-e", "失败戊路", "工部", "失败自测")
            assert _entry(reg, "auto-e") is not None, "入账失败藏了在干的人"
            assert w["ledger"]["ok"] is False and w["ledger"]["error"], w
            assert "警告" in buf.getvalue() and "无账" in buf.getvalue(), \
                buf.getvalue()
            os.environ["WORKERS_LEDGER"] = str(ledger)
            # 补登已交付双条件跳过; 单前缀照入账防洗白
            w = register(reg, "backfill-x", "补登已交付·自测", "工部",
                         "补登已交付自测")
            assert w["ledger"]["skipped"] and \
                all(i["登记id"] != "backfill-x" for i in items()), w
            w = register(reg, "backfill-y", "普通路", "工部", "单前缀自测")
            assert w["ledger"]["created"], w
            # 隔离登记表未显式指定账本: 不写真账本, 明标跳过
            os.environ.pop("WORKERS_LEDGER", None)
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                w = register(reg, "auto-f", "隔离路", "工部", "隔离自测")
            assert w["ledger"]["skipped"] and \
                "隔离" in w["ledger"]["reason"], w
            assert "警告" in buf.getvalue(), buf.getvalue()
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    print("workers.py selftest-ledger OK: 新登记自动入账阻塞明标, "
          "重复/已有承诺不重复, 同id换活warning走stderr不新建, "
          "刑部审查换门下, 关开关不入账, "
          "入账失败警告登记不失败, 补登双条件跳过单条件照入, "
          "隔离未指定账本不写真账本")
    return 0


def selftest_guard():
    """隔离自测自动心跳 (临时登记表): run 包装心跳前进+退出自动 finish;
    watch-pid 守护心跳前进, 被看进程被杀后自动 finish 且心跳停住不前进。
    隔离口径关开路自动入账, 不写真账本。"""
    os.environ["WORKERS_AUTO_LEDGER"] = "0"
    with tempfile.TemporaryDirectory() as td:
        reg = Path(td) / "workers-live.json"
        # run 包装: 子进程睡 3.2 秒, 间隔 1 秒心跳应至少前进一次, 退出自动收工。
        rc = run_wrapped(reg, "t-run", "自测run路", "工部", "run包装自测",
                         [sys.executable, "-c", "import time; time.sleep(3.2)"],
                         interval=1)
        w = _entry(reg, "t-run")
        assert rc == 0 and w["finishedAt"] and w["finishReason"] == "run-exit" \
            and w["exitCode"] == 0, w
        assert w["heartbeatAt"] > w["startedAt"], f"run 心跳没前进: {w}"
        # run 命令起不来: 不留假在干。
        rc = run_wrapped(reg, "t-bad", "自测坏命令", "工部", "spawn失败自测",
                         ["/nonexistent/workers-selftest-cmd"], interval=1)
        w = _entry(reg, "t-bad")
        assert rc == 127 and w["finishReason"] == "spawn-failed" and w["finishedAt"], w
        # watch-pid 守护: 盯一个 sleep 进程, 心跳自动前进; 杀掉它守护自动收工。
        sleeper = subprocess.Popen([sys.executable, "-c",
                                    "import time; time.sleep(60)"])
        try:
            w = register_watch(reg, "t-watch", "自测守护路", "工部", "守护自测",
                               sleeper.pid, interval=1)
            assert w.get("guardianPid") and pid_alive(w["guardianPid"]), w
            hb0 = w["heartbeatAt"]
            for _ in range(50):
                if _entry(reg, "t-watch")["heartbeatAt"] > hb0:
                    break
                time.sleep(0.2)
            assert _entry(reg, "t-watch")["heartbeatAt"] > hb0, "守护心跳没前进"
            sleeper.kill(); sleeper.wait()
            for _ in range(50):
                if _entry(reg, "t-watch").get("finishedAt"):
                    break
                time.sleep(0.2)
            w = _entry(reg, "t-watch")
            assert w.get("finishedAt") and w.get("finishReason") == "watch-pid-exit", w
            hb_dead = w["heartbeatAt"]
            time.sleep(2.5)
            assert _entry(reg, "t-watch")["heartbeatAt"] == hb_dead, \
                "进程死后心跳还在前进 = 无条件续命造假"
        finally:
            if sleeper.poll() is None:
                sleeper.kill(); sleeper.wait()
        # ---- 刑部条件3: 同 id 接管, 旧 run 退出不误 finish 新登记 ----
        import threading
        run_rc = {}
        t = threading.Thread(
            target=lambda: run_rc.setdefault(
                "rc", run_wrapped(
                    reg, "t-takeover", "旧run路", "工部", "接管自测旧路",
                    [sys.executable, "-c", "import time; time.sleep(3)"],
                    interval=1)),
            daemon=True)
        t.start()
        for _ in range(50):
            if _entry(reg, "t-takeover"):
                break
            time.sleep(0.1)
        time.sleep(0.3)
        register(reg, "t-takeover", "新接管路", "工部", "接管自测新路")
        t.join(timeout=10)
        w = _entry(reg, "t-takeover")
        assert run_rc.get("rc") == 0 and not w.get("finishedAt") \
            and w["name"] == "新接管路", \
            f"旧 run 退出误 finish 了新登记: {w}"
        finish(reg, "t-takeover")
        # ---- 刑部条件3: 旧守护被接管后不复活心跳、不误 finish ----
        sleeper2 = subprocess.Popen([sys.executable, "-c",
                                     "import time; time.sleep(60)"])
        try:
            w = register_watch(reg, "t-guard-take", "旧守护路", "工部",
                               "守护接管自测", sleeper2.pid, interval=1)
            gpid = w["guardianPid"]
            assert w.get("guardianStart"), f"守护没记启动时刻: {w}"
            register(reg, "t-guard-take", "接管新路", "工部", "守护接管新路")
            hb_take = _entry(reg, "t-guard-take")["heartbeatAt"]
            time.sleep(2.5)  # 旧守护至少醒两轮
            w = _entry(reg, "t-guard-take")
            assert w["heartbeatAt"] == hb_take and not w.get("finishedAt"), \
                f"旧守护复活给新登记心跳/finish: {w}"
            sleeper2.kill(); sleeper2.wait()
            time.sleep(2.5)
            w = _entry(reg, "t-guard-take")
            assert not w.get("finishedAt"), \
                f"被看进程死后旧守护误 finish 新登记: {w}"
            assert not pid_alive(gpid), "旧守护未退场"
        finally:
            if sleeper2.poll() is None:
                sleeper2.kill(); sleeper2.wait()
        finish(reg, "t-guard-take")
        # ---- 刑部条件3: 杀守护验启动时刻, pid 复用不误杀无辜 ----
        innocent = subprocess.Popen([sys.executable, "-c",
                                     "import time; time.sleep(60)"])
        try:
            register(reg, "t-kill-guard", "杀守护自测", "工部", "启动时刻自测")

            def plant(doc, start):
                e = _find(doc, "t-kill-guard")
                e["guardianPid"] = innocent.pid
                e["guardianStart"] = start
            _mutate(reg, lambda doc: plant(doc, "1"))  # 假启动时刻=pid复用
            finish(reg, "t-kill-guard")
            time.sleep(0.5)
            assert innocent.poll() is None, "启动时刻对不上还杀了无辜进程"
            register(reg, "t-kill-guard", "杀守护自测2", "工部", "启动时刻自测2")
            _mutate(reg, lambda doc: plant(doc, proc_starttime(innocent.pid)))
            finish(reg, "t-kill-guard")
            innocent.wait(timeout=5)  # 启动时刻对得上才真停守护
        finally:
            if innocent.poll() is None:
                innocent.kill(); innocent.wait()
        # ---- 刑部条件4: run 到顶停心跳留明标, 不 kill 子进程 ----
        cap_rc = {}
        t = threading.Thread(
            target=lambda: cap_rc.setdefault(
                "rc", run_wrapped(
                    reg, "t-cap", "上限自测路", "工部", "run上限自测",
                    [sys.executable, "-c", "import time; time.sleep(5)"],
                    interval=1, max_hours=2 / 3600)),  # 上限 2 秒
            daemon=True)
        t.start()
        time.sleep(3.5)  # 已过上限, 子进程还活着
        w = _entry(reg, "t-cap")
        assert w.get("heartbeatStoppedReason") == "run-max-hours" \
            and not w.get("finishedAt"), f"到顶未停心跳明标: {w}"
        hb_cap = w["heartbeatAt"]
        time.sleep(1.5)
        assert _entry(reg, "t-cap")["heartbeatAt"] == hb_cap, \
            "到顶后心跳还在前进 = 挂死子进程无限续命"
        t.join(timeout=10)
        w = _entry(reg, "t-cap")
        assert cap_rc.get("rc") == 0 and w.get("finishedAt") \
            and w["heartbeatAt"] == hb_cap, \
            f"子进程真退出后应 finish 且心跳停在上限前: {w}"
        # watch-pid 不存在: 拒绝登记, 不造假人。
        try:
            register_watch(reg, "t-ghost", "自测假人", "工部", "假pid自测", 999999)
            raise AssertionError("假 watch-pid 竟登记成功")
        except SystemExit:
            assert _entry(reg, "t-ghost") is None
    print("workers.py selftest-guard OK: run 心跳前进+退出自动finish, "
          "watch-pid 守护心跳前进/进程死自动finish且心跳停, 假pid拒绝登记, "
          "同id接管旧run/旧守护不误finish不复活, 杀守护验启动时刻不误杀, "
          "run到顶停心跳明标不kill子进程")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--selftest", action="store_true", help="临时文件自测, 不动真登记表")
    ap.add_argument("--selftest-ledger", action="store_true",
                    help="开路即入账自测 (临时账本, 不动真账本)")
    ap.add_argument("--selftest-guard", action="store_true",
                    help="自动心跳自测 (run 包装+watch-pid 守护, 约 10 秒)")
    sub = ap.add_subparsers(dest="cmd")
    for cmd in ("register", "run", "heartbeat", "finish", "list"):
        p = sub.add_parser(cmd)
        if cmd != "list":
            p.add_argument("--id", required=True, help="路 id, 同一路固定不变")
        if cmd in ("register", "run"):
            p.add_argument("--name", required=True, help="中文名, 界面上显示这个")
            p.add_argument("--fn", required=True, help="部门/职能, 如 工部")
            p.add_argument("--task", required=True, help="正在干的任务一句话")
            p.add_argument("--model", default="Muse")
            p.add_argument("--seat", type=int, default=0)
            p.add_argument("--cwd", default="")
            p.add_argument("--interval", type=float, default=60,
                           help="自动心跳间隔秒 (默认 60, 下限 1)")
        if cmd == "register":
            p.add_argument("--watch-pid", type=int, default=None,
                           help="盯住的执行进程 pid: 活着自动心跳, 死了自动 finish")
        if cmd in ("register", "run"):
            p.add_argument("--max-hours", type=float, default=12,
                           help="自动心跳上限小时 (默认 12, run 与守护一致; "
                                "到顶停心跳留过期明标, 不冒充干完)")
        if cmd == "run":
            p.add_argument("command", nargs=argparse.REMAINDER,
                           help="-- 之后是要跑的命令 (登记/心跳/收工全自动)")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.selftest_ledger:
        return selftest_ledger()
    if a.selftest_guard:
        return selftest_guard()
    path = registry_path()
    if a.cmd == "register" and a.watch_pid:
        print(json.dumps(register_watch(path, a.id, a.name, a.fn, a.task,
                                        a.watch_pid, a.model, a.seat, a.cwd,
                                        a.interval, a.max_hours),
                         ensure_ascii=False))
    elif a.cmd == "register":
        print(json.dumps(register(path, a.id, a.name, a.fn, a.task, a.model, a.seat, a.cwd),
                         ensure_ascii=False))
    elif a.cmd == "run":
        cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
        return run_wrapped(path, a.id, a.name, a.fn, a.task, cmd,
                           a.model, a.seat, a.cwd, a.interval, a.max_hours)
    elif a.cmd == "heartbeat":
        print(json.dumps(heartbeat(path, a.id), ensure_ascii=False))
    elif a.cmd == "finish":
        print(json.dumps(finish(path, a.id), ensure_ascii=False))
    elif a.cmd == "list":
        doc = _load(path)
        for w in doc["workers"]:
            print(f"{status_of(w):8} {w.get('id')} {w.get('name')} [{w.get('fn')}] "
                  f"{w.get('task')} 心跳={w.get('heartbeatAt')}"
                  + (f" 结束={w['finishedAt']}" if w.get("finishedAt") else "")
                  + (f" 心跳已停({w['heartbeatStoppedReason']} "
                     f"{w.get('heartbeatStoppedAt')}, 超上限明标)"
                     if w.get("heartbeatStoppedReason") else ""))
        if not doc["workers"]:
            print("(登记表为空)")
    else:
        ap.print_help()
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
