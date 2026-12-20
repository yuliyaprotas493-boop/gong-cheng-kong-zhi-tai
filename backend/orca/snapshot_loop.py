#!/usr/bin/env python3
"""snapshot_loop.py — 常驻快照重产+发布循环 (2026-12-18 工部)。

病点: collector --watch 每 30s 刷 sessions-live/feed, 但 console-snapshot.json
只在手动跑 refresh.py 时重产, publish_web 也只在 refresh 收尾跑。没人手动刷,
快照就停在旧时刻, 页面看到的「在干人数」随数据过期衰减归零。

本循环每 interval 秒做一轮:
  0. context_guard.py --read-only   先刷 backend/data/context-live.json 真水位
     (2026-12-18 水位急修: 此前水位只靠手动 refresh, 快照每 30s 重产却
     一直打包旧水位; 只读模式不执行压缩处置, 处置仍归 refresh --once。
     本步失败不连坐快照发布, 但 contextError/年龄进心跳明标, 页面按
     generatedAt 显示过期。SNAPSHOT_CONTEXT_REFRESH=0 可关。)
  1. console-core snapshot <data>   重产 backend/data/console-snapshot.json
  2. publish_web.py --files console-snapshot.json  只发布快照到 public/ (其余文件归 refresh)
  2b. publish_web.py --files health-live.json  每轮把 watchdog health 一次调用
     同源双发到 public 与已存在的 dist (唯一写者 publish_web, 源见其头注;
     刑部审第二阶段收口条件1: dist 里 build 带入的只是构建时快照, 服务 dist
     时若不持续双发, at 停住横幅 5 分钟后转过期)。健康步失败不连坐快照,
     healthError/healthAgeSec/healthOuts (逐目录 at/年龄) 进心跳明标, 页面
     横幅按 at 年龄校验过期转 unknown, 不拿旧 health 冒充现状。
  2c. hud/bot_quota.py 重算席位额度投影 + publish_web 同源双发
     bot-quota-live.json 到 public 与已存在的 dist (2026-12-19 稳定
     收口条件2: 此前 bot_quota 只在手动 refresh 全刷链里跑、publish
     全量只在 refresh 收尾, 常驻 watchdog 是 orca-trial 旧链只同步
     quota-live 不跑 bot_quota, 席位层停 94 分钟、public 停 20 小时
     与 quota-live 不一致)。bot_quota.py 仍是投影唯一写者 (读
     quota-live, checkedAt 每轮推进; quota 过期时 stale 明标照发,
     不拿旧 stale=false 拷贝冒充), publish_web 仍是同源唯一写者。
     失败不连坐快照, botQuotaError/checkedAt/年龄/逐目录进心跳明标。
     SNAPSHOT_BOT_QUOTA_REFRESH=0 可关。
  2d. publish_web.py --files skill-registry-live.json 每轮同源双发
     public 与已存在的 dist (2026-12-19 加速学习9-B: 此前该文件只在
     refresh 全量 publish 时进 public/dist, live_producers_loop 每 120s
     只产 backend/data 版, 周期链供给有缺口)。生产仍归
     live_producers_loop 的 skills 步, 发布唯一写者仍 publish_web,
     本步不重算不直写。源缺失/过期 (generatedAt 年龄 >300s, 生产周期
     120s 的 2.5 倍)/state=error/同源不一致进心跳
     skillRegistryError 明标不假绿, 失败不连坐快照。
     心跳透传源 degraded/degradedReasons/residualCounts 为
     skillRegistryDegraded/DegradedReasons/ResidualCounts
     (加速学习25+返工, 判定面与前端 getSkillRegistry+
     normalizeSkillRegistryDegraded 对齐: schema 须
     console-skill-registry/v1、state 须四白名单
     unregistered/empty/ok/error, 不符恒 null+[]+null 且
     skillRegistryError 明标 schema/state 形状问题; 源为合法
     JSON 非对象 ([]/null/字符串) 守卫不崩、心跳照落盘、
     error 明标非对象; counts 任一键 >2^53-1 按畸形
     degraded=null/counts=null、合格 reasons 照透传;
     畸形/缺失/跨字段矛盾 degraded=null 不假绿;
     degraded=true 时 skillRegistryError 明标降级不背书,
     与既有过期/发布错误并存追加不覆盖, 不连坐快照 ok)。
     SNAPSHOT_SKILL_REGISTRY_REFRESH=0 可关。
  2i. publish_web.py --files sansheng-live.json 每轮同源双发
     public 与已存在的 dist (2026-12-20 邮箱意见P8: 此前该文件
     只在 refresh 全量 publish 时进 public, dist 只是 build 时
     拷贝的旧 public; live_producers_loop 每 120s 只产
     backend/data 版, public/dist 两份停 11:05:57Z 约 10.3h
     被 600s 阈值标 stale, 静态路径送达未闭)。生产仍归
     live_producers_loop 的 sansheng 步, 发布唯一写者仍
     publish_web, 本步不重算不直写。源缺失/过期 (generatedAt
     年龄 >300s, 生产周期 120s 的 2.5 倍; 前端 stale 阈值
     600s 不变)/schema 非 console-sansheng/v1/同源不一致进
     心跳 sanshengError 明标不假绿, 失败不连坐快照。
     SNAPSHOT_SANSHENG_REFRESH=0 可关。常驻旧进程须经官方
     --stop/--start 重启才生效, 本批不重启生产进程明标残余。
  2j. publish_web.py --files dashboard-live.json 每轮同源双发
     public 与已存在的 dist (2026-12-20 邮箱意见P9, P8 sansheng
     同型缺口: 此前只在 refresh 全量 publish 时进 public、dist
     为 build 时旧拷贝, public/dist 两份停 2026-12-19T18:53:52
     +08:00)。生产仍归 live_producers_loop dashboard 步
     (refresh._dashboard_lane, 文件年龄 >900s 才重扫, 扫描预算
     120s), 发布唯一写者仍 publish_web, 本步不重算不直写。
     源缺失/过期 (generatedAt 年龄 >1800s, 生产触发年龄 900s
     的 2 倍; 前端 getDashboard 只验 schema
     console-dashboard/v1 并按 generatedAt 显示年龄, 阈值不变)/
     schema 不符/同源不一致进心跳 dashboardError 明标不假绿,
     失败不连坐快照。SNAPSHOT_DASHBOARD_REFRESH=0 可关。
  2k. publish_web.py --files realtime-search-live.json 每轮同源
     双发 public 与已存在的 dist (2026-12-20 邮箱意见P9 同型
     缺口: public/dist 两份停 2026-12-19T11:05:57Z)。生产仍归
     live_producers_loop realtime 步 (collector/
     realtime_search.py 每 120s 产 backend/data 版), 发布唯一
     写者仍 publish_web, 本步不重算不直写。源缺失/过期
     (generatedAt 年龄 >300s, 生产周期 120s 的 2.5 倍)/schema
     非 console-realtime-search/v1 (与前端 getRealtimeSearch
     同口径)/同源不一致进心跳 realtimeSearchError 明标不假
     绿, 失败不连坐快照。SNAPSHOT_REALTIME_SEARCH_REFRESH=0
     可关。2j/2k 常驻旧进程须经官方 --stop/--start 重启才
     生效, 本批不重启任何常驻进程明标残余, 静态送达未闭
     不冒充。
  2e. collector/tasks_live.py 生产 + publish_web.py --files
     tasks-live.json 同源双发 public 与已存在的 dist (2026-12-19
     加速前端12-A 建、返工收口: 生产原归 live_producers_loop tasks
     步, 但该 loop 无 --stop, 常驻旧进程不重启生产步永不生效,
     tasks-live 300s 过期前端转明标, 接通不稳定; 本 loop 有官方
     --stop/--start, 故生产收进本步)。每轮先子进程跑 tasks_live.py
     只读投影承诺账本产 backend/data/tasks-live.json (唯一生产者),
     再经 publish_web 唯一写者一次调用双发。生产失败明标
     tasksError 不连坐快照, 旧供给照发但过期 (generatedAt 年龄
     >300s) 明标不假绿; 源缺失/state=error/同源不一致同样明标。
     SNAPSHOT_TASKS_REFRESH=0 关整步 (生产+发布都不跑)。
  2f. scripts/advisory_live.py 只读组装 + publish_web.py --files
     advisory-live.json 同源双发 public 与已存在的 dist
     (2026-12-19 DeepSeek编码5: advisory 附加核对前端读取方)。
     生产节流 90s (要跑 succession_probe --no-trace 约 8-10s,
     SNAPSHOT_ADVISORY_MIN_INTERVAL_SEC 可调), 其余轮只双发;
     生成器只读 (不写账本/store、不跑 alarm tick), 源读不到
     state=degraded 明标照发, rc=1 是 degraded 不是崩溃。生产
     失败/源缺失/state=degraded/过期 (>300s)/同源不一致进心跳
     advisoryError 明标不连坐快照, advisory 永不改既有判定。
     SNAPSHOT_ADVISORY_REFRESH=0 关整步。
  2h. scripts/supervisor_liveness_live.py 只读组装 + publish_web.py
     --files supervisor-liveness-live.json 同源双发 public 与已存在
     的 dist (2026-12-20 免费池11: 监督存活 display 前端读取方)。
     每轮生产 (只读账本+登记复用唯一判定, 无节流), 生成器源读不到
     state=degraded 明标照发 rc=1 不是崩溃, 疑似卡死是业务判定
     rc=0。生产失败/源缺失/state=degraded/过期 (>300s)/同源不一致
     进心跳 supervisorLivenessError 明标不连坐快照。
     SNAPSHOT_SUPERVISOR_LIVENESS_REFRESH=0 关整步。
  2g. 心跳脱敏投影 (加速学习27): 心跳含 pid/本机绝对路径/指纹,
     严禁原样发布; 第 4 步心跳首写后跑
     scripts/heartbeat_projection.py 只读心跳文件白名单投影产
     backend/data/snapshot-loop-public.json
     (snapshot-loop-public/v1, 源坏 degraded 明标照发 rc=1 不是
     崩溃), 再经 publish_web 唯一写者同源双发 public 与已存在
     的 dist; 投影结果 heartbeatProjectionState/Error 回写心跳
     (不在投影白名单内, 下轮投影不含之, 无递归), 失败明标不
     连坐快照 ok。SNAPSHOT_HEARTBEAT_PROJECTION_REFRESH=0 关整步。
  同型非对象守卫 (加速学习26): 2c bot-quota/2e tasks/2f advisory
  源为合法 JSON 非对象 (list/str/num/bool/null) 时经共用
  load_json_object 置 {} 不崩 cycle/心跳, 对应
  botQuotaError/tasksError/advisoryError 明标源形状不对 (与既有
  错误并存追加), 透传字段恒 None 不假绿 (botQuotaStale=None
  是未知, 不是 stale=false), 不连坐快照 ok; advisory 节流探针
  adv_doc0 非对象年龄恒 None 触发重产自愈, 终局以 adv_doc
  明标为准; advisory reasons 非字符串项安全拼接不崩 join。
  3. 校验 public/console-snapshot.json 与 data 版逐字节一致且 generatedAt 新鲜
  4. 写心跳 backend/data/snapshot-loop-live.json (lastOk/lastError/cycles/pid
     + contextGeneratedAt/contextAgeSec/contextError)

红线:
  - 单实例 (flock 贯穿 watch 生命周期 + pidfile), 已在跑不重复起;
    --once 与 refresh 手动 snapshot/publish 步同锁互斥, 拿不到锁跳过明标不双写。
  - 快照步失败就不发布, 不拿旧快照冒充新一轮; 心跳如实标 stale 与错误。
  - 发布校验不过 (字节不一致/过期) 同样标失败, 下一轮重试, 失败退避上限 5 分钟。
  - 只写 data/public 供给文件, 不读凭据, 不推云端。

用法:
  python3 snapshot_loop.py --once            # 跑一轮, 打印 JSON, rc 0/1
  python3 snapshot_loop.py --watch 30        # 前台常驻循环 (默认 30s)
  python3 snapshot_loop.py --start           # 后台常驻 (单实例), 等首轮心跳
  python3 snapshot_loop.py --stop            # 停常驻
  python3 snapshot_loop.py --status          # 心跳+进程+快照年龄
  python3 snapshot_loop.py --selftest        # 隔离自测 (假 core/publish, 不动真数据)
环境变量: CONSOLE_DATA_DIR / CONSOLE_CORE_BIN / PUBLISH_WEB_PY / SNAPSHOT_PUBLISH_OUT
         / SNAPSHOT_HEALTH_EXTRA_OUTS (冒号分隔的 health 额外同源根; 未设时
           PUBLISH_OUT 为仓内 public 且 dist 存在则自动双发 dist, 设空串关)
         / CONTEXT_GUARD_PY / SNAPSHOT_CONTEXT_REFRESH
         / TASKS_LIVE_PY / SNAPSHOT_TASKS_REFRESH
"""
import argparse, fcntl, hashlib, json, os, signal, subprocess, sys, tempfile, time
from datetime import datetime, timezone
from pathlib import Path

# --- 结构化降级日志 (外审修复4, 2026-12-19): 静默吞错改计数+限流日志 ---
# 固定键 site:ExcType 防膨胀; 首次与每 100 次落一行 stderr JSON, 其余只计数;
# 日志自身失败只计数不连坐主流程。计数现读取面为 stderr 降级行;
# degraded_counts() 为 accessor (snapshot_loop 已接心跳 degradedCounts,
# 其余模块未接状态面、重启清零, 明标不冒充已接)。
_DEGRADED_COUNTS = {}
def _degraded(site, exc):
    key = site + ":" + type(exc).__name__
    n = _DEGRADED_COUNTS.get(key, 0) + 1
    _DEGRADED_COUNTS[key] = n
    if n == 1 or n % 100 == 0:
        try:
            print(json.dumps({"degraded": True, "module": __name__,
                              "site": site, "error": type(exc).__name__,
                              "message": _degraded_msg(exc), "count": n,
                              "at": int(time.time())}, ensure_ascii=False),
                  file=sys.stderr, flush=True)
        except Exception:
            _DEGRADED_COUNTS[key + ":logfail"] = \
                _DEGRADED_COUNTS.get(key + ":logfail", 0) + 1

def _degraded_msg(exc):
    """落日志前脱敏 (刑部条件2): home 路径缩写 + 疑似令牌参数值打码。"""
    import re as _re
    msg = str(exc)[:400].replace(str(Path.home()), "~")
    msg = _re.sub(r"/home/[^/\s\"']+", "~", msg)
    msg = _re.sub(r"(?i)(bearer)([\"':= ]+)[^\s\"',}]+", r"\1\2***", msg)
    msg = _re.sub(r"(?i)(token|api[_-]?key|secret|password|passwd|"
                  r"authorization)([\"':= ]+)(?:bearer[\"':= ]+)?[^\s\"',}]+",
                  r"\1\2***", msg)
    return msg[:200]
def degraded_counts():
    return dict(_DEGRADED_COUNTS)


HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
REPO = BACKEND.parent
def _env_path(name, default):
    return Path(os.environ.get(name, str(default))).expanduser().resolve()
DATA = _env_path("CONSOLE_DATA_DIR", BACKEND / "data")
CORE_BIN = _env_path("CONSOLE_CORE_BIN", BACKEND / "core-rust/target/release/console-core")
PUBLISH_WEB = _env_path("PUBLISH_WEB_PY", BACKEND / "hud/publish_web.py")
PUBLISH_OUT = _env_path("SNAPSHOT_PUBLISH_OUT", REPO / "public")
# health 额外同源根: None=自动 (public+已存在的 dist), 列表=显式 (可空)
_health_extra_env = os.environ.get("SNAPSHOT_HEALTH_EXTRA_OUTS")
HEALTH_EXTRA_OUTS = (None if _health_extra_env is None else
                     [Path(x).expanduser().resolve()
                      for x in _health_extra_env.split(":") if x.strip()])


def health_outs():
    """本轮 health 同源根清单: 主发布目录 + 额外目录 (去重)。
    自动档每轮现查 dist 是否存在: build 后 dist 出现即开始双发,
    不必重启循环; dist 不存在不凭空造目录冒充部署。"""
    outs = [PUBLISH_OUT]
    extra = HEALTH_EXTRA_OUTS
    if extra is None:
        extra = [REPO / "dist"] if (PUBLISH_OUT == REPO / "public"
                                    and (REPO / "dist").is_dir()) else []
    for o in extra:
        if o not in outs:
            outs.append(o)
    return outs
CONTEXT_GUARD = _env_path("CONTEXT_GUARD_PY", HERE / "context_guard.py")
CONTEXT_REFRESH = os.environ.get("SNAPSHOT_CONTEXT_REFRESH", "1") != "0"
BOT_QUOTA_PY = _env_path("BOT_QUOTA_PY", BACKEND / "hud/bot_quota.py")
BOT_QUOTA_REFRESH = os.environ.get("SNAPSHOT_BOT_QUOTA_REFRESH", "1") != "0"
SKILL_REGISTRY_REFRESH = os.environ.get("SNAPSHOT_SKILL_REGISTRY_REFRESH", "1") != "0"
SKILL_REGISTRY_STALE_SEC = 300  # 生产周期 120s, 超 2.5 倍未推进明标过期
SANSHENG_REFRESH = os.environ.get("SNAPSHOT_SANSHENG_REFRESH", "1") != "0"
SANSHENG_STALE_SEC = 300  # 生产周期 120s, 超 2.5 倍未推进明标过期 (前端 stale 600s 不变)
SANSHENG_SCHEMA = "console-sansheng/v1"  # 与前端 getSansheng 同口径
DASHBOARD_REFRESH = os.environ.get("SNAPSHOT_DASHBOARD_REFRESH", "1") != "0"
# dashboard 生产触发年龄 900s (live_producers_loop 年龄闸) + 扫描
# 预算 120s, 健康年龄可达约 1140s; 1800s = 触发年龄 2 倍未推进
# 才明标过期, 不拿 sansheng 的 300s 误标健康供给。
DASHBOARD_STALE_SEC = 1800
DASHBOARD_SCHEMA = "console-dashboard/v1"  # 与前端 getDashboard 同口径
REALTIME_SEARCH_REFRESH = os.environ.get(
    "SNAPSHOT_REALTIME_SEARCH_REFRESH", "1") != "0"
REALTIME_SEARCH_STALE_SEC = 300  # 生产周期 120s, 超 2.5 倍未推进明标过期
REALTIME_SEARCH_SCHEMA = "console-realtime-search/v1"  # 与前端 getRealtimeSearch 同口径
TASKS_LIVE_PY = _env_path("TASKS_LIVE_PY", BACKEND / "collector/tasks_live.py")
TASKS_REFRESH = os.environ.get("SNAPSHOT_TASKS_REFRESH", "1") != "0"
TASKS_STALE_SEC = 300  # 本步每轮 (30s) 生产, 超 300s 未推进即生产步停更明标
ADVISORY_LIVE_PY = _env_path("ADVISORY_LIVE_PY", REPO / "scripts/advisory_live.py")
ADVISORY_REFRESH = os.environ.get("SNAPSHOT_ADVISORY_REFRESH", "1") != "0"
# advisory 生产要跑 succession_probe --no-trace (实测约 8-10s), 节流
# 90s 才重产, 其余轮只双发既有供给; 超 300s 未推进明标过期不假绿。
ADVISORY_MIN_INTERVAL_SEC = float(
    os.environ.get("SNAPSHOT_ADVISORY_MIN_INTERVAL_SEC", "90"))
ADVISORY_STALE_SEC = 300
SUPERVISOR_LIVENESS_LIVE_PY = _env_path(
    "SUPERVISOR_LIVENESS_LIVE_PY",
    REPO / "scripts/supervisor_liveness_live.py")
SUPERVISOR_LIVENESS_REFRESH = os.environ.get(
    "SNAPSHOT_SUPERVISOR_LIVENESS_REFRESH", "1") != "0"
SUPERVISOR_LIVENESS_STALE_SEC = 300  # 每轮生产, 超 300s 未推进明标过期
HEARTBEAT_PROJECTION_PY = _env_path(
    "HEARTBEAT_PROJECTION_PY", REPO / "scripts/heartbeat_projection.py")
HEARTBEAT_PROJECTION_REFRESH = \
    os.environ.get("SNAPSHOT_HEARTBEAT_PROJECTION_REFRESH", "1") != "0"
SNAPSHOT = DATA / "console-snapshot.json"
PUBLISHED = PUBLISH_OUT / "console-snapshot.json"
HEARTBEAT = DATA / "snapshot-loop-live.json"
PIDFILE = DATA / ".snapshot-loop.pid"
LOCKFILE = DATA / ".snapshot-loop.lock"
LOGFILE = DATA / "snapshot-loop.log"
DEFAULT_INTERVAL = 30
FRESH_SEC = 120          # 发布后 generatedAt 年龄上限, 超了算没真更新
MAX_BACKOFF = 300


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def atomic_write_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + "-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def snapshot_generated_at(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8")).get("generatedAt")
    except Exception:
        return None


def age_sec(iso):
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return round((datetime.now(timezone.utc) - dt).total_seconds(), 1)
    except Exception:
        return None


def load_json_object(path):
    """读供给 JSON 并守卫顶层形状 (加速学习26, 与学习25 sr_doc
    同口径推广到 bq/tk/adv): 返回 (doc, parsed, non_object)。
    合法 JSON 非对象 (list/str/num/bool/null) 时 doc={} 不崩
    cycle/心跳, non_object=True 强制调用方在对应 *Error 明标
    形状问题, 不当合法空源假绿; 缺失/坏 JSON parsed=False,
    走既有缺失明标不叠噪声。"""
    try:
        loaded = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}, False, False
    if isinstance(loaded, dict):
        return loaded, True, False
    return {}, True, True


def append_error(result, key, note):
    """形状/degraded 明标追加: 与既有错误并存不覆盖。"""
    result[key] = (result[key] + "; " + note
                   if result.get(key) else note)


def reasons_text(value):
    """advisory reasons 安全拼接: list 逐项 str(), 非 list
    str() 截断; reasons=[1,2]/字符串时不崩 join。"""
    if isinstance(value, list):
        return "; ".join(str(x) for x in value)[:200]
    return str(value or "")[:200]


_current = {"proc": None}
def run(cmd, timeout, env=None):
    t0 = time.time()
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env=env)
        _current["proc"] = proc
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill(); out, err = proc.communicate()
            return {"ok": False, "rc": None, "sec": round(time.time() - t0, 2),
                    "err": f"超时 {timeout}s 已杀"}
        return {"ok": proc.returncode == 0, "rc": proc.returncode,
                "sec": round(time.time() - t0, 2),
                "err": "" if proc.returncode == 0 else (err or out or "").strip()[-400:]}
    except Exception as e:
        return {"ok": False, "rc": None, "sec": round(time.time() - t0, 2), "err": str(e)[:400]}
    finally:
        _current["proc"] = None



SKILL_RESIDUAL_KEYS = ("legacy", "noncanonical", "homeResidual",
                       "unbound", "invalid", "orphan")
# 前端判定面 (src/api.ts getSkillRegistry 先验 schema+state 四白名单,
# normalizeSkillRegistryDegraded counts 用 Number.isSafeInteger):
# 心跳同口径, 坏供给不背书假绿 (加速学习25返工条件2)。
SKILL_REGISTRY_SCHEMA = "console-skill-registry/v1"
SKILL_REGISTRY_STATES = ("unregistered", "empty", "ok", "error")
SKILL_RESIDUAL_MAX = 2 ** 53 - 1


def skill_registry_degraded(doc):
    """源 degraded 三字段归一透传 (加速学习25+返工)。

    判定面与前端 getSkillRegistry+normalizeSkillRegistryDegraded
    一致, 不另立第二套: doc 非 dict、schema 不符
    console-skill-registry/v1、或 state 不在四白名单
    (unregistered/empty/ok/error) 恒 (None, [], None);
    error/unregistered (含源缺失/不可解析 doc={}) 恒同上;
    ok/empty 时 false 仅当 reasons 为空数组且 residualCounts 六键
    齐全 (不多不少)、均为 0..2^53-1 整数 (bool 不算 int,
    超安全整数按畸形) 且全 0; true 仅当 reasons 非空全非空
    字符串且 counts 至少一键 >0。degraded 非布尔、reasons/counts
    缺失或畸形、或三字段跨字段矛盾, 一律 degraded=None
    (未知不假绿); reasons 形状合格才透传否则 [], counts 形状
    合格才透传否则 None。"""
    if (not isinstance(doc, dict)
            or doc.get("schema") != SKILL_REGISTRY_SCHEMA
            or doc.get("state") not in SKILL_REGISTRY_STATES
            or doc.get("state") not in ("ok", "empty")):
        return None, [], None
    reasons = doc.get("degradedReasons")
    reasons_ok = (isinstance(reasons, list)
                  and all(isinstance(x, str) and x.strip() for x in reasons))
    counts = doc.get("residualCounts")
    counts_ok = (isinstance(counts, dict)
                 and set(counts) == set(SKILL_RESIDUAL_KEYS)
                 and all(isinstance(counts[k], int)
                         and not isinstance(counts[k], bool)
                         and 0 <= counts[k] <= SKILL_RESIDUAL_MAX
                         for k in SKILL_RESIDUAL_KEYS))
    if not isinstance(doc.get("degraded"), bool) or not reasons_ok or not counts_ok:
        return None, (reasons if reasons_ok else []), (counts if counts_ok else None)
    any_residual = any(counts[k] > 0 for k in SKILL_RESIDUAL_KEYS)
    consistent = (bool(reasons) and any_residual) if doc["degraded"] \
        else (not reasons and not any_residual)
    return (doc["degraded"] if consistent else None), reasons, counts

def publish_live_step(result, prefix, filename, schema, stale_sec,
                      refresh_on, switch_name, label, producer):
    """周期同源双发步 (P9 2j/2k, 照 P8 2i sansheng 模式): 生产
    归 live_producers_loop, 本步只经 publish_web 唯一写者一次
    调用双发 public+已存在 dist, 不重算不直写。源缺失/过期/
    schema 不符/同源不一致进 result[<prefix>Error] 明标不假绿,
    失败不连坐快照 ok。心跳字段 <prefix>Step/GeneratedAt/
    AgeSec/Outs/Error。"""
    outs = health_outs()
    src = DATA / filename
    step_key, err_key = prefix + "Step", prefix + "Error"
    if not refresh_on:
        result[step_key] = {"ok": False, "skipped": True,
                            "err": f"{switch_name}=0 已关{label}周期发布"}
        result[err_key] = result[step_key]["err"]
    elif not src.exists():
        result[step_key] = {"ok": False,
                            "err": f"{filename} 源缺失: {src} ({producer}未产出)"}
        result[err_key] = result[step_key]["err"] + ", 本轮不发布, 同源旧拷贝不冒充新供给"
    elif not PUBLISH_WEB.exists():
        result[step_key] = {"ok": False, "err": f"publish_web.py 不在: {PUBLISH_WEB}"}
        result[err_key] = result[step_key]["err"]
    else:
        cmd = [sys.executable, str(PUBLISH_WEB)]
        for o in outs:
            cmd += ["--out", str(o)]
        cmd += ["--files", filename]
        step = run(cmd, timeout=60,
                   env={**os.environ, "CONSOLE_DATA_DIR": str(DATA)})
        result[step_key] = step
        if not step["ok"]:
            result[err_key] = (f"{prefix} 同源发布失败: "
                               + (step["err"] or f"rc={step['rc']}"))
    doc, parsed, non_object = load_json_object(src)
    result[prefix + "GeneratedAt"] = doc.get("generatedAt")
    result[prefix + "AgeSec"] = age_sec(doc.get("generatedAt"))
    rows = []
    for o in outs:
        gen = None
        same = False
        try:
            gen = json.loads((o / filename).read_text(
                encoding="utf-8")).get("generatedAt")
            same = src.exists() and sha256(o / filename) == sha256(src)
        except Exception as _degraded_exc:
            _degraded(f"snapshot_loop.cycle:{prefix}-outs", _degraded_exc)
        rows.append({"out": str(o), "generatedAt": gen,
                     "ageSec": age_sec(gen), "matchesData": same})
    result[prefix + "Outs"] = rows
    if err_key not in result:
        if non_object or (parsed and doc.get("schema") != schema):
            result[err_key] = (
                f"{filename} 形状不对 (非对象或 schema="
                f"{doc.get('schema')!r} 不是 {schema}), "
                "前端拒读, 照发旧供给明标不假绿")
        elif not doc.get("generatedAt"):
            result[err_key] = f"{filename} 不存在或无 generatedAt, {label}数据读不到"
        elif result[prefix + "AgeSec"] is None or result[prefix + "AgeSec"] > stale_sec or result[prefix + "AgeSec"] < -5:
            result[err_key] = (f"{label}供给过期: generatedAt={doc.get('generatedAt')} "
                               f"年龄={result[prefix + 'AgeSec']}s > {stale_sec}s, "
                               f"{producer}可能停更, 照发旧供给明标不假绿")
        elif any(not r["matchesData"] for r in rows):
            result[err_key] = (f"{prefix} 同源副本与 data 版不一致: "
                               + "; ".join(f"{r['out']} generatedAt={r['generatedAt']}"
                                           for r in rows))


def cycle(state):
    """一轮重产+发布+校验。state 跨轮累计 cycles/failures, 返回本轮结果。"""
    state["cycles"] += 1
    result = {"cycle": state["cycles"], "at": now_iso(), "ok": False}
    # 0) 水位先刷再打包: context_guard 只读重算 context-live.json
    # (读 collector 镜像的 sessions-live, 逐家真上下文)。失败不连坐
    # 快照发布 (干活人数仍要新), 但明标 contextError + 年龄进心跳,
    # 页面水位行按 generatedAt 显示过期, 不拿旧水位冒充实时。
    context_live = DATA / "context-live.json"
    if not CONTEXT_REFRESH:
        result["contextStep"] = {"ok": False, "skipped": True,
                                 "err": "SNAPSHOT_CONTEXT_REFRESH=0 已关水位刷新"}
        result["contextError"] = result["contextStep"]["err"]
    elif not CONTEXT_GUARD.exists():
        result["contextStep"] = {"ok": False, "err": f"context_guard.py 不在: {CONTEXT_GUARD}"}
        result["contextError"] = result["contextStep"]["err"]
    else:
        ctx_env = {**os.environ, "CONSOLE_DATA_DIR": str(DATA)}
        ctx = run([sys.executable, str(CONTEXT_GUARD), "--read-only"],
                  timeout=60, env=ctx_env)
        result["contextStep"] = ctx
        if not ctx["ok"]:
            result["contextError"] = "水位刷新失败, 本轮打包的是旧水位: " + (ctx["err"] or f"rc={ctx['rc']}")
    ctx_gen = snapshot_generated_at(context_live) if context_live.exists() else None
    result["contextGeneratedAt"] = ctx_gen
    result["contextAgeSec"] = age_sec(ctx_gen)
    if ctx_gen is None and "contextError" not in result:
        result["contextError"] = "context-live.json 不存在或无 generatedAt, 水位读不到"
    # 2b) health-live 同源双发 (与快照独立, 失败明标不连坐):
    # 一次 publish_web 调用同时写 public 与 dist, 同一份字节唯一写者
    h_outs = health_outs()
    if not PUBLISH_WEB.exists():
        result["healthStep"] = {"ok": False, "err": f"publish_web.py 不在: {PUBLISH_WEB}"}
        result["healthError"] = result["healthStep"]["err"]
    else:
        h_env = {**os.environ, "CONSOLE_DATA_DIR": str(DATA)}
        h_cmd = [sys.executable, str(PUBLISH_WEB)]
        for o in h_outs:
            h_cmd += ["--out", str(o)]
        h_cmd += ["--files", "health-live.json"]
        hstep = run(h_cmd, timeout=60, env=h_env)
        result["healthStep"] = hstep
        if not hstep["ok"]:
            result["healthError"] = "health-live 发布失败: " + (hstep["err"] or f"rc={hstep['rc']}")
    health_rows = []
    for o in h_outs:
        at = None
        try:
            at = json.loads((o / "health-live.json").read_text(
                encoding="utf-8")).get("at")
        except Exception as _degraded_exc:
            _degraded("snapshot_loop.cycle:354", _degraded_exc)
        health_rows.append({"out": str(o), "at": at, "ageSec": age_sec(at)})
    result["healthOuts"] = health_rows
    health_at = health_rows[0]["at"] if health_rows else None
    result["healthAt"] = health_at
    result["healthAgeSec"] = age_sec(health_at)
    if "healthError" not in result:
        bad = [r for r in health_rows if r["at"] is None]
        if bad:
            result["healthError"] = ("同源 health-live.json 不存在或无 at: "
                                     + ", ".join(r["out"] for r in bad)
                                     + ", 横幅将明标未接通/未知")
        elif len({r["at"] for r in health_rows}) > 1:
            result["healthError"] = ("health 同源双发 at 不一致: "
                                     + "; ".join(f"{r['out']} at={r['at']}"
                                                 for r in health_rows))
    # 2c) bot-quota 席位投影重算+同源双发 (稳定收口条件2, 失败明标不连坐):
    # bot_quota.py 读本轮 quota-live 重算 checkedAt; rc=1 是 stale 明标
    # (quota 过期) 不是崩溃, 照发 stale 投影不拿旧 stale=false 冒充。
    bq_outs = health_outs()
    bq_file = DATA / "bot-quota-live.json"
    if not BOT_QUOTA_REFRESH:
        result["botQuotaStep"] = {"ok": False, "skipped": True,
                                  "err": "SNAPSHOT_BOT_QUOTA_REFRESH=0 已关席位额度刷新"}
        result["botQuotaError"] = result["botQuotaStep"]["err"]
    elif not BOT_QUOTA_PY.exists():
        result["botQuotaStep"] = {"ok": False,
                                  "err": f"bot_quota.py 不在: {BOT_QUOTA_PY}"}
        result["botQuotaError"] = result["botQuotaStep"]["err"]
    else:
        bq_env = {**os.environ, "CONSOLE_DATA_DIR": str(DATA),
                  "QUOTA_SRC": str(DATA / "quota-live.json")}
        bq = run([sys.executable, str(BOT_QUOTA_PY)], timeout=60, env=bq_env)
        result["botQuotaStep"] = bq
        if bq["rc"] not in (0, 1):
            result["botQuotaError"] = ("bot_quota 重算失败, 本轮发的是旧投影: "
                                       + (bq["err"] or f"rc={bq['rc']}"))
        elif not PUBLISH_WEB.exists():
            result["botQuotaError"] = f"publish_web.py 不在: {PUBLISH_WEB}"
        else:
            p_cmd = [sys.executable, str(PUBLISH_WEB)]
            for o in bq_outs:
                p_cmd += ["--out", str(o)]
            p_cmd += ["--files", "bot-quota-live.json"]
            pstep = run(p_cmd, timeout=60,
                        env={**os.environ, "CONSOLE_DATA_DIR": str(DATA)})
            result["botQuotaPublishStep"] = pstep
            if not pstep["ok"]:
                result["botQuotaError"] = ("bot-quota 同源发布失败: "
                                           + (pstep["err"] or f"rc={pstep['rc']}"))
    bq_doc, _bq_parsed, bq_non_object = load_json_object(bq_file)
    result["botQuotaCheckedAt"] = bq_doc.get("checkedAt")
    result["botQuotaAgeSec"] = age_sec(bq_doc.get("checkedAt"))
    result["botQuotaQuotaFetchedAt"] = bq_doc.get("quotaFetchedAt")
    result["botQuotaStale"] = bq_doc.get("stale")
    result["botQuotaTruthRefresh"] = bq_doc.get("truthRefresh")
    bq_rows = []
    for o in bq_outs:
        at = None
        same = False
        try:
            at = json.loads((o / "bot-quota-live.json").read_text(
                encoding="utf-8")).get("checkedAt")
            same = bq_file.exists() and sha256(o / "bot-quota-live.json") == sha256(bq_file)
        except Exception as _degraded_exc:
            _degraded("snapshot_loop.cycle:419", _degraded_exc)
        bq_rows.append({"out": str(o), "checkedAt": at,
                        "ageSec": age_sec(at), "matchesData": same})
    result["botQuotaOuts"] = bq_rows
    if "botQuotaError" not in result:
        if not bq_doc.get("checkedAt"):
            result["botQuotaError"] = "bot-quota-live.json 不存在或无 checkedAt, 席位额度读不到"
        elif any(not r["matchesData"] for r in bq_rows):
            result["botQuotaError"] = ("bot-quota 同源副本与 data 版不一致: "
                                       + "; ".join(f"{r['out']} checkedAt={r['checkedAt']}"
                                                   for r in bq_rows))
    if bq_non_object:
        # 合法 JSON 非对象: checkedAt/stale 等恒 None (未知不假绿,
        # stale=None 不是 stale=false), 形状明标与既有错误并存追加
        append_error(result, "botQuotaError",
                     "bot-quota-live.json 源形状不对 (非对象, 合法 JSON "
                     "但不是对象), 席位额度读不到不假绿")
    # 2d) skill-registry-live 周期同源双发 (加速学习9-B, 失败明标不连坐):
    # 生产归 live_producers_loop skills 步 (每 120s 产 backend/data 版),
    # 本步只经 publish_web 唯一写者一次调用双发 public+已存在 dist,
    # 不重算、不直写。源缺失/过期/state=error 明标不假绿。
    sr_outs = health_outs()
    sr_file = DATA / "skill-registry-live.json"
    if not SKILL_REGISTRY_REFRESH:
        result["skillRegistryStep"] = {"ok": False, "skipped": True,
                                       "err": "SNAPSHOT_SKILL_REGISTRY_REFRESH=0 已关技能登记周期发布"}
        result["skillRegistryError"] = result["skillRegistryStep"]["err"]
    elif not sr_file.exists():
        result["skillRegistryStep"] = {"ok": False,
                                       "err": f"skill-registry-live.json 源缺失: {sr_file} (live_producers_loop skills 步未产出)"}
        result["skillRegistryError"] = result["skillRegistryStep"]["err"] + ", 本轮不发布, 同源旧拷贝不冒充新供给"
    elif not PUBLISH_WEB.exists():
        result["skillRegistryStep"] = {"ok": False, "err": f"publish_web.py 不在: {PUBLISH_WEB}"}
        result["skillRegistryError"] = result["skillRegistryStep"]["err"]
    else:
        sr_cmd = [sys.executable, str(PUBLISH_WEB)]
        for o in sr_outs:
            sr_cmd += ["--out", str(o)]
        sr_cmd += ["--files", "skill-registry-live.json"]
        sr_step = run(sr_cmd, timeout=60,
                      env={**os.environ, "CONSOLE_DATA_DIR": str(DATA)})
        result["skillRegistryStep"] = sr_step
        if not sr_step["ok"]:
            result["skillRegistryError"] = ("skill-registry 同源发布失败: "
                                            + (sr_step["err"] or f"rc={sr_step['rc']}"))
    # 合法 JSON 非对象守卫 (学习25返工条件1, 学习26抽共用
    # load_json_object): 非对象置 {} 不崩, shape 标记强制走
    # 下方明标, degraded 恒 null+[]+null 不假绿。
    sr_doc, sr_parsed, sr_non_object = load_json_object(sr_file)
    result["skillRegistryGeneratedAt"] = sr_doc.get("generatedAt")
    result["skillRegistryAgeSec"] = age_sec(sr_doc.get("generatedAt"))
    result["skillRegistryState"] = sr_doc.get("state")
    result["skillRegistryByStatus"] = sr_doc.get("byStatus")
    result["skillRegistryEventCount"] = sr_doc.get("eventCount")
    (result["skillRegistryDegraded"], result["skillRegistryDegradedReasons"],
     result["skillRegistryResidualCounts"]) = skill_registry_degraded(sr_doc)
    sr_rows = []
    for o in sr_outs:
        gen = None
        same = False
        try:
            gen = json.loads((o / "skill-registry-live.json").read_text(
                encoding="utf-8")).get("generatedAt")
            same = sr_file.exists() and sha256(o / "skill-registry-live.json") == sha256(sr_file)
        except Exception as _degraded_exc:
            _degraded("snapshot_loop.cycle:484", _degraded_exc)
        sr_rows.append({"out": str(o), "generatedAt": gen,
                        "ageSec": age_sec(gen), "matchesData": same})
    result["skillRegistryOuts"] = sr_rows
    if "skillRegistryError" not in result:
        if not sr_doc.get("generatedAt"):
            result["skillRegistryError"] = "skill-registry-live.json 不存在或无 generatedAt, 技能登记读不到"
        elif sr_doc.get("state") == "error":
            result["skillRegistryError"] = ("技能登记源 state=error: "
                                            + str(sr_doc.get("reason") or "账本重放损坏"))
        elif result["skillRegistryAgeSec"] is None or result["skillRegistryAgeSec"] > SKILL_REGISTRY_STALE_SEC or result["skillRegistryAgeSec"] < -5:
            result["skillRegistryError"] = (f"技能登记供给过期: generatedAt={sr_doc.get('generatedAt')} "
                                            f"年龄={result['skillRegistryAgeSec']}s > {SKILL_REGISTRY_STALE_SEC}s, "
                                            "live_producers_loop skills 步可能停更, 照发旧供给明标不假绿")
        elif any(not r["matchesData"] for r in sr_rows):
            result["skillRegistryError"] = ("skill-registry 同源副本与 data 版不一致: "
                                            + "; ".join(f"{r['out']} generatedAt={r['generatedAt']}"
                                                        for r in sr_rows))
    # 形状/degraded 明标追加 (不覆盖既有源缺失/过期/发布错误,
    # 不连坐快照 ok): 非对象/schema/state 不符与前端拒读同口径
    # 明标 (返工条件1/2); true=降级不背书; ok/empty 但
    # null=未知不假绿。error/unregistered 正确 schema 的 null
    # 是既定未知口径, 已由 state 明标, 不重复追加。源缺失/坏
    # JSON (未解析) 只走既有缺失明标, 不叠加 schema/state 噪声。
    sr_deg_note = None
    if sr_non_object:
        sr_deg_note = ("技能登记源形状不对 (非对象, 合法 JSON 但不是"
                       "对象), 前端拒读, degraded=null+[]+null 不假绿")
    elif sr_parsed and (sr_doc.get("schema") != SKILL_REGISTRY_SCHEMA
                        or sr_doc.get("state") not in SKILL_REGISTRY_STATES):
        sr_shape = []
        if sr_doc.get("schema") != SKILL_REGISTRY_SCHEMA:
            sr_shape.append(f"schema={sr_doc.get('schema')!r} 不是 "
                            f"{SKILL_REGISTRY_SCHEMA}")
        if sr_doc.get("state") not in SKILL_REGISTRY_STATES:
            sr_shape.append(f"state={sr_doc.get('state')!r} 不在四白名单 "
                            "unregistered/empty/ok/error")
        sr_deg_note = ("技能登记源形状不对 (" + "; ".join(sr_shape)
                       + "), 前端拒读, degraded=null+[]+null 不假绿")
    elif result["skillRegistryDegraded"] is True:
        sr_deg_note = ("技能登记降级兼容读 (degraded=true, 不背书): "
                       + "、".join(result["skillRegistryDegradedReasons"])
                       + "; 计数照常透传, 残余未清不假绿")
    elif (sr_doc.get("state") in ("ok", "empty")
          and result["skillRegistryDegraded"] is None):
        sr_counts = sr_doc.get("residualCounts")
        sr_over = (isinstance(sr_counts, dict) and any(
            isinstance(v, int) and not isinstance(v, bool)
            and v > SKILL_RESIDUAL_MAX for v in sr_counts.values()))
        sr_deg_note = ("技能登记降级状态未知 (degraded=null, 源字段"
                       "缺失/畸形/跨字段矛盾"
                       + (", 含 residualCounts 超安全整数 2^53-1"
                          if sr_over else "")
                       + "), 不假绿")
    if sr_deg_note:
        result["skillRegistryError"] = (
            result["skillRegistryError"] + "; " + sr_deg_note
            if result.get("skillRegistryError") else sr_deg_note)
    # 2i) sansheng-live 周期同源双发 (邮箱意见P8, 失败明标不连坐):
    # 生产归 live_producers_loop sansheng 步 (每 120s 产
    # backend/data 版), 此前只在 refresh 全量 publish 时进
    # public、dist 为 build 时旧拷贝, 两份停 11:05:57Z 约
    # 10.3h; 本步只经 publish_web 唯一写者一次调用双发
    # public+已存在 dist, 不重算、不直写。源缺失/过期/schema
    # 不符/同源不一致明标不假绿。
    ss_outs = health_outs()
    ss_file = DATA / "sansheng-live.json"
    if not SANSHENG_REFRESH:
        result["sanshengStep"] = {"ok": False, "skipped": True,
                                  "err": "SNAPSHOT_SANSHENG_REFRESH=0 已关三省周期发布"}
        result["sanshengError"] = result["sanshengStep"]["err"]
    elif not ss_file.exists():
        result["sanshengStep"] = {"ok": False,
                                  "err": f"sansheng-live.json 源缺失: {ss_file} (live_producers_loop sansheng 步未产出)"}
        result["sanshengError"] = result["sanshengStep"]["err"] + ", 本轮不发布, 同源旧拷贝不冒充新供给"
    elif not PUBLISH_WEB.exists():
        result["sanshengStep"] = {"ok": False, "err": f"publish_web.py 不在: {PUBLISH_WEB}"}
        result["sanshengError"] = result["sanshengStep"]["err"]
    else:
        ss_cmd = [sys.executable, str(PUBLISH_WEB)]
        for o in ss_outs:
            ss_cmd += ["--out", str(o)]
        ss_cmd += ["--files", "sansheng-live.json"]
        ss_step = run(ss_cmd, timeout=60,
                      env={**os.environ, "CONSOLE_DATA_DIR": str(DATA)})
        result["sanshengStep"] = ss_step
        if not ss_step["ok"]:
            result["sanshengError"] = ("sansheng 同源发布失败: "
                                       + (ss_step["err"] or f"rc={ss_step['rc']}"))
    ss_doc, ss_parsed, ss_non_object = load_json_object(ss_file)
    result["sanshengGeneratedAt"] = ss_doc.get("generatedAt")
    result["sanshengAgeSec"] = age_sec(ss_doc.get("generatedAt"))
    ss_rows = []
    for o in ss_outs:
        gen = None
        same = False
        try:
            gen = json.loads((o / "sansheng-live.json").read_text(
                encoding="utf-8")).get("generatedAt")
            same = ss_file.exists() and sha256(o / "sansheng-live.json") == sha256(ss_file)
        except Exception as _degraded_exc:
            _degraded("snapshot_loop.cycle:sansheng-outs", _degraded_exc)
        ss_rows.append({"out": str(o), "generatedAt": gen,
                        "ageSec": age_sec(gen), "matchesData": same})
    result["sanshengOuts"] = ss_rows
    if "sanshengError" not in result:
        if ss_non_object or (ss_parsed
                             and ss_doc.get("schema") != SANSHENG_SCHEMA):
            result["sanshengError"] = (
                "sansheng-live.json 形状不对 (非对象或 schema="
                f"{ss_doc.get('schema')!r} 不是 {SANSHENG_SCHEMA}), "
                "前端拒读, 照发旧供给明标不假绿")
        elif not ss_doc.get("generatedAt"):
            result["sanshengError"] = "sansheng-live.json 不存在或无 generatedAt, 三省数据读不到"
        elif result["sanshengAgeSec"] is None or result["sanshengAgeSec"] > SANSHENG_STALE_SEC or result["sanshengAgeSec"] < -5:
            result["sanshengError"] = (f"三省供给过期: generatedAt={ss_doc.get('generatedAt')} "
                                       f"年龄={result['sanshengAgeSec']}s > {SANSHENG_STALE_SEC}s, "
                                       "live_producers_loop sansheng 步可能停更, 照发旧供给明标不假绿")
        elif any(not r["matchesData"] for r in ss_rows):
            result["sanshengError"] = ("sansheng 同源副本与 data 版不一致: "
                                       + "; ".join(f"{r['out']} generatedAt={r['generatedAt']}"
                                                   for r in ss_rows))
    # 2j/2k) dashboard/realtime-search 周期同源双发 (邮箱意见P9,
    # 照 2i sansheng 模式, 失败明标不连坐): 生产归
    # live_producers_loop dashboard 步 (年龄 >900s 才重扫)/
    # realtime 步 (每 120s), 此前只在 refresh 全量 publish 时
    # 进 public、dist 为 build 时旧拷贝; 本步只经 publish_web
    # 唯一写者一次调用双发 public+已存在 dist, 不重算不直写。
    publish_live_step(result, "dashboard", "dashboard-live.json",
                      DASHBOARD_SCHEMA, DASHBOARD_STALE_SEC,
                      DASHBOARD_REFRESH, "SNAPSHOT_DASHBOARD_REFRESH",
                      "数据仪表盘", "live_producers_loop dashboard 步")
    publish_live_step(result, "realtimeSearch", "realtime-search-live.json",
                      REALTIME_SEARCH_SCHEMA, REALTIME_SEARCH_STALE_SEC,
                      REALTIME_SEARCH_REFRESH,
                      "SNAPSHOT_REALTIME_SEARCH_REFRESH",
                      "实时搜查", "live_producers_loop realtime 步")
    # 2e) tasks-live 生产+同源双发 (加速前端12-A 返工, 失败明标不连坐):
    # 生产收进本步 (live_producers_loop 无 --stop, 常驻旧进程不重启
    # 生产步永不生效; 本 loop 有官方 --stop/--start 可控重启)。
    # 每轮先子进程跑 tasks_live.py 只读投影承诺账本产 data 版, 再经
    # publish_web 唯一写者一次调用双发 public+已存在 dist。生产失败
    # 明标 tasksError, 旧供给照发但过期明标, 不拿旧拷贝冒充新供给。
    tk_outs = health_outs()
    tk_file = DATA / "tasks-live.json"
    tk_produce_err = None
    if not TASKS_REFRESH:
        result["tasksProduceStep"] = {"ok": False, "skipped": True,
                                      "err": "SNAPSHOT_TASKS_REFRESH=0 已关任务真源生产+发布整步"}
        result["tasksStep"] = {"ok": False, "skipped": True,
                               "err": result["tasksProduceStep"]["err"]}
        result["tasksError"] = result["tasksStep"]["err"]
    else:
        if not TASKS_LIVE_PY.exists():
            result["tasksProduceStep"] = {"ok": False,
                                          "err": f"tasks_live.py 不在: {TASKS_LIVE_PY}"}
            tk_produce_err = result["tasksProduceStep"]["err"]
        else:
            tk_prod = run([sys.executable, str(TASKS_LIVE_PY)], timeout=60,
                          env={**os.environ, "CONSOLE_DATA_DIR": str(DATA)})
            result["tasksProduceStep"] = tk_prod
            if not tk_prod["ok"]:
                tk_produce_err = ("tasks_live 生产失败: "
                                  + (tk_prod["err"] or f"rc={tk_prod['rc']}"))
        if not tk_file.exists():
            result["tasksStep"] = {"ok": False,
                                   "err": f"tasks-live.json 源缺失: {tk_file} (本步生产未产出)"}
            result["tasksError"] = ((tk_produce_err + "; ") if tk_produce_err else "") \
                + result["tasksStep"]["err"] + ", 本轮不发布, 同源旧拷贝不冒充新供给"
        elif not PUBLISH_WEB.exists():
            result["tasksStep"] = {"ok": False, "err": f"publish_web.py 不在: {PUBLISH_WEB}"}
            result["tasksError"] = ((tk_produce_err + "; ") if tk_produce_err else "") \
                + result["tasksStep"]["err"]
        else:
            tk_cmd = [sys.executable, str(PUBLISH_WEB)]
            for o in tk_outs:
                tk_cmd += ["--out", str(o)]
            tk_cmd += ["--files", "tasks-live.json"]
            tk_step = run(tk_cmd, timeout=60,
                          env={**os.environ, "CONSOLE_DATA_DIR": str(DATA)})
            result["tasksStep"] = tk_step
            if not tk_step["ok"]:
                result["tasksError"] = ((tk_produce_err + "; ") if tk_produce_err else "") \
                    + "tasks 同源发布失败: " + (tk_step["err"] or f"rc={tk_step['rc']}")
            elif tk_produce_err:
                result["tasksError"] = tk_produce_err + ", 本轮照发旧供给"
    tk_doc, _tk_parsed, tk_non_object = load_json_object(tk_file)
    result["tasksGeneratedAt"] = tk_doc.get("generatedAt")
    result["tasksAgeSec"] = age_sec(tk_doc.get("generatedAt"))
    result["tasksState"] = tk_doc.get("state")
    result["tasksTotal"] = tk_doc.get("total")
    result["tasksByStatus"] = tk_doc.get("byStatus")
    result["tasksByMappedStatus"] = tk_doc.get("byMappedStatus")
    tk_rows = []
    for o in tk_outs:
        gen = None
        same = False
        try:
            gen = json.loads((o / "tasks-live.json").read_text(
                encoding="utf-8")).get("generatedAt")
            same = tk_file.exists() and sha256(o / "tasks-live.json") == sha256(tk_file)
        except Exception as _degraded_exc:
            _degraded("snapshot_loop.cycle:607", _degraded_exc)
        tk_rows.append({"out": str(o), "generatedAt": gen,
                        "ageSec": age_sec(gen), "matchesData": same})
    result["tasksOuts"] = tk_rows
    if "tasksError" in result:
        # 生产失败照发旧供给时, 过期/损坏状态追加明标, 不被生产错误吞掉
        if tk_doc.get("state") == "error":
            result["tasksError"] += ("; 旧供给 state=error: "
                                     + str(tk_doc.get("reason") or "承诺账本投影损坏"))
        elif (result["tasksAgeSec"] is not None
              and (result["tasksAgeSec"] > TASKS_STALE_SEC or result["tasksAgeSec"] < -5)):
            result["tasksError"] += (f"; 旧供给已过期: generatedAt={tk_doc.get('generatedAt')} "
                                     f"年龄={result['tasksAgeSec']}s > {TASKS_STALE_SEC}s, 明标不假绿")
    elif not tk_doc.get("generatedAt"):
        result["tasksError"] = "tasks-live.json 不存在或无 generatedAt, 任务真源读不到"
    elif tk_doc.get("state") == "error":
        result["tasksError"] = ("任务真源源 state=error: "
                                + str(tk_doc.get("reason") or "承诺账本投影损坏"))
    elif result["tasksAgeSec"] is None or result["tasksAgeSec"] > TASKS_STALE_SEC or result["tasksAgeSec"] < -5:
        result["tasksError"] = (f"任务真源供给过期: generatedAt={tk_doc.get('generatedAt')} "
                                f"年龄={result['tasksAgeSec']}s > {TASKS_STALE_SEC}s, "
                                "snapshot_loop 2e 生产步未推进, 照发旧供给明标不假绿")
    elif any(not r["matchesData"] for r in tk_rows):
        result["tasksError"] = ("tasks 同源副本与 data 版不一致: "
                                + "; ".join(f"{r['out']} generatedAt={r['generatedAt']}"
                                            for r in tk_rows))
    if tk_non_object:
        append_error(result, "tasksError",
                     "tasks-live.json 源形状不对 (非对象, 合法 JSON "
                     "但不是对象), 任务真源读不到不假绿")
    # 2f) advisory-live 节流生产+同源双发 (DeepSeek编码5, 失败明标
    # 不连坐): 生成器只读组装 (succession_probe --no-trace + alarm
    # 只读字段函数 + store 原始记录, 不写账本/store、不跑 tick),
    # rc=1 是 state=degraded 明标照发不是崩溃; 节流窗内只双发。
    adv_outs = health_outs()
    adv_file = DATA / "advisory-live.json"
    adv_produce_err = None
    if not ADVISORY_REFRESH:
        result["advisoryProduceStep"] = {"ok": False, "skipped": True,
                                         "err": "SNAPSHOT_ADVISORY_REFRESH=0 已关 advisory 生产+发布整步"}
        result["advisoryStep"] = {"ok": False, "skipped": True,
                                  "err": result["advisoryProduceStep"]["err"]}
        result["advisoryError"] = result["advisoryStep"]["err"]
    else:
        adv_doc0, _a0_parsed, _a0_non_object = load_json_object(adv_file)
        adv_age0 = age_sec(adv_doc0.get("generatedAt"))
        if adv_age0 is not None and 0 <= adv_age0 < ADVISORY_MIN_INTERVAL_SEC:
            result["advisoryProduceStep"] = {
                "ok": True, "skipped": True,
                "err": f"节流: advisory 供给年龄 {adv_age0}s < "
                       f"{ADVISORY_MIN_INTERVAL_SEC}s, 本轮只双发不重产"}
        elif not ADVISORY_LIVE_PY.exists():
            result["advisoryProduceStep"] = {
                "ok": False,
                "err": f"advisory_live.py 不在: {ADVISORY_LIVE_PY}"}
            adv_produce_err = result["advisoryProduceStep"]["err"]
        else:
            adv_prod = run([sys.executable, str(ADVISORY_LIVE_PY),
                            "--data-dir", str(DATA)], timeout=90)
            result["advisoryProduceStep"] = adv_prod
            if adv_prod["rc"] not in (0, 1):
                adv_produce_err = ("advisory 生产失败: "
                                   + (adv_prod["err"] or f"rc={adv_prod['rc']}"))
        if not adv_file.exists():
            result["advisoryStep"] = {
                "ok": False,
                "err": f"advisory-live.json 源缺失: {adv_file} (本步生产未产出)"}
            result["advisoryError"] = ((adv_produce_err + "; ") if adv_produce_err else "") \
                + result["advisoryStep"]["err"] + ", 本轮不发布, 同源旧拷贝不冒充新供给"
        elif not PUBLISH_WEB.exists():
            result["advisoryStep"] = {"ok": False,
                                      "err": f"publish_web.py 不在: {PUBLISH_WEB}"}
            result["advisoryError"] = ((adv_produce_err + "; ") if adv_produce_err else "") \
                + result["advisoryStep"]["err"]
        else:
            adv_cmd = [sys.executable, str(PUBLISH_WEB)]
            for o in adv_outs:
                adv_cmd += ["--out", str(o)]
            adv_cmd += ["--files", "advisory-live.json"]
            adv_step = run(adv_cmd, timeout=60,
                           env={**os.environ, "CONSOLE_DATA_DIR": str(DATA)})
            result["advisoryStep"] = adv_step
            if not adv_step["ok"]:
                result["advisoryError"] = ("advisory 同源发布失败: "
                                           + (adv_step["err"] or f"rc={adv_step['rc']}"))
            elif adv_produce_err:
                result["advisoryError"] = adv_produce_err + ", 本轮照发旧供给"
    adv_doc, _adv_parsed, adv_non_object = load_json_object(adv_file)
    result["advisoryGeneratedAt"] = adv_doc.get("generatedAt")
    result["advisoryAgeSec"] = age_sec(adv_doc.get("generatedAt"))
    result["advisoryState"] = adv_doc.get("state")
    adv_rows = []
    for o in adv_outs:
        gen = None
        same = False
        try:
            gen = json.loads((o / "advisory-live.json").read_text(
                encoding="utf-8")).get("generatedAt")
            same = adv_file.exists() and sha256(o / "advisory-live.json") == sha256(adv_file)
        except Exception as _degraded_exc:
            _degraded("snapshot_loop.cycle:707", _degraded_exc)
        adv_rows.append({"out": str(o), "generatedAt": gen,
                         "ageSec": age_sec(gen), "matchesData": same})
    result["advisoryOuts"] = adv_rows
    if "advisoryError" in result:
        if adv_doc.get("state") == "degraded":
            result["advisoryError"] += ("; 供给 state=degraded: "
                                        + reasons_text(adv_doc.get("reasons")))
        elif (result["advisoryAgeSec"] is not None
              and (result["advisoryAgeSec"] > ADVISORY_STALE_SEC
                   or result["advisoryAgeSec"] < -5)):
            result["advisoryError"] += (
                f"; 旧供给已过期: generatedAt={adv_doc.get('generatedAt')} "
                f"年龄={result['advisoryAgeSec']}s > {ADVISORY_STALE_SEC}s, 明标不假绿")
    elif not adv_doc.get("generatedAt"):
        result["advisoryError"] = "advisory-live.json 不存在或无 generatedAt, advisory 读不到"
    elif adv_doc.get("state") == "degraded":
        result["advisoryError"] = ("advisory 供给 state=degraded: "
                                   + reasons_text(adv_doc.get("reasons")))
    elif result["advisoryAgeSec"] is None or result["advisoryAgeSec"] > ADVISORY_STALE_SEC or result["advisoryAgeSec"] < -5:
        result["advisoryError"] = (f"advisory 供给过期: generatedAt={adv_doc.get('generatedAt')} "
                                   f"年龄={result['advisoryAgeSec']}s > {ADVISORY_STALE_SEC}s, "
                                   "snapshot_loop 2f 生产步未推进, 照发旧供给明标不假绿")
    elif any(not r["matchesData"] for r in adv_rows):
        result["advisoryError"] = ("advisory 同源副本与 data 版不一致: "
                                   + "; ".join(f"{r['out']} generatedAt={r['generatedAt']}"
                                               for r in adv_rows))
    if adv_non_object:
        append_error(result, "advisoryError",
                     "advisory-live.json 源形状不对 (非对象, 合法 JSON "
                     "但不是对象), advisory 读不到不假绿")
    # 2h) supervisor-liveness-live 每轮生产+同源双发 (免费池11, 失败
    # 明标不连坐): 生成器只读组装监督存活判定+display, rc=1 是
    # state=degraded 明标照发不是崩溃, 疑似卡死 rc=0 业务判定。
    sl_outs = health_outs()
    sl_file = DATA / "supervisor-liveness-live.json"
    sl_produce_err = None
    if not SUPERVISOR_LIVENESS_REFRESH:
        result["supervisorLivenessProduceStep"] = {
            "ok": False, "skipped": True,
            "err": "SNAPSHOT_SUPERVISOR_LIVENESS_REFRESH=0 已关监督存活生产+发布整步"}
        result["supervisorLivenessStep"] = {
            "ok": False, "skipped": True,
            "err": result["supervisorLivenessProduceStep"]["err"]}
        result["supervisorLivenessError"] = \
            result["supervisorLivenessStep"]["err"]
    else:
        if not SUPERVISOR_LIVENESS_LIVE_PY.exists():
            result["supervisorLivenessProduceStep"] = {
                "ok": False,
                "err": f"supervisor_liveness_live.py 不在: {SUPERVISOR_LIVENESS_LIVE_PY}"}
            sl_produce_err = result["supervisorLivenessProduceStep"]["err"]
        else:
            sl_prod = run([sys.executable,
                           str(SUPERVISOR_LIVENESS_LIVE_PY),
                           "--data-dir", str(DATA)], timeout=60)
            result["supervisorLivenessProduceStep"] = sl_prod
            if sl_prod["rc"] not in (0, 1):
                sl_produce_err = ("监督存活生产失败: "
                                  + (sl_prod["err"]
                                     or f"rc={sl_prod['rc']}"))
        if not sl_file.exists():
            result["supervisorLivenessStep"] = {
                "ok": False,
                "err": f"supervisor-liveness-live.json 源缺失: {sl_file} (本步生产未产出)"}
            result["supervisorLivenessError"] = \
                ((sl_produce_err + "; ") if sl_produce_err else "") \
                + result["supervisorLivenessStep"]["err"] \
                + ", 本轮不发布, 同源旧拷贝不冒充新供给"
        elif not PUBLISH_WEB.exists():
            result["supervisorLivenessStep"] = {
                "ok": False, "err": f"publish_web.py 不在: {PUBLISH_WEB}"}
            result["supervisorLivenessError"] = \
                ((sl_produce_err + "; ") if sl_produce_err else "") \
                + result["supervisorLivenessStep"]["err"]
        else:
            sl_cmd = [sys.executable, str(PUBLISH_WEB)]
            for o in sl_outs:
                sl_cmd += ["--out", str(o)]
            sl_cmd += ["--files", "supervisor-liveness-live.json"]
            sl_step = run(sl_cmd, timeout=60,
                          env={**os.environ, "CONSOLE_DATA_DIR": str(DATA)})
            result["supervisorLivenessStep"] = sl_step
            if not sl_step["ok"]:
                result["supervisorLivenessError"] = (
                    "监督存活同源发布失败: "
                    + (sl_step["err"] or f"rc={sl_step['rc']}"))
            elif sl_produce_err:
                result["supervisorLivenessError"] = \
                    sl_produce_err + ", 本轮照发旧供给"
    sl_doc, _sl_parsed, sl_non_object = load_json_object(sl_file)
    result["supervisorLivenessGeneratedAt"] = sl_doc.get("generatedAt")
    result["supervisorLivenessAgeSec"] = age_sec(sl_doc.get("generatedAt"))
    result["supervisorLivenessState"] = sl_doc.get("state")
    result["supervisorLivenessCounts"] = sl_doc.get("counts")
    sl_rows = []
    for o in sl_outs:
        gen = None
        same = False
        try:
            gen = json.loads(
                (o / "supervisor-liveness-live.json").read_text(
                    encoding="utf-8")).get("generatedAt")
            same = sl_file.exists() and sha256(
                o / "supervisor-liveness-live.json") == sha256(sl_file)
        except Exception as _degraded_exc:
            _degraded("snapshot_loop.cycle:supervisorLiveness", _degraded_exc)
        sl_rows.append({"out": str(o), "generatedAt": gen,
                        "ageSec": age_sec(gen), "matchesData": same})
    result["supervisorLivenessOuts"] = sl_rows
    if "supervisorLivenessError" in result:
        if sl_doc.get("state") == "degraded":
            result["supervisorLivenessError"] += (
                "; 供给 state=degraded: "
                + reasons_text(sl_doc.get("reasons")))
        elif (result["supervisorLivenessAgeSec"] is not None
              and (result["supervisorLivenessAgeSec"]
                   > SUPERVISOR_LIVENESS_STALE_SEC
                   or result["supervisorLivenessAgeSec"] < -5)):
            result["supervisorLivenessError"] += (
                f"; 旧供给已过期: generatedAt={sl_doc.get('generatedAt')} "
                f"年龄={result['supervisorLivenessAgeSec']}s > "
                f"{SUPERVISOR_LIVENESS_STALE_SEC}s, 明标不假绿")
    elif not sl_doc.get("generatedAt"):
        result["supervisorLivenessError"] = \
            "supervisor-liveness-live.json 不存在或无 generatedAt, 监督存活读不到"
    elif sl_doc.get("state") == "degraded":
        result["supervisorLivenessError"] = (
            "监督存活供给 state=degraded: "
            + reasons_text(sl_doc.get("reasons")))
    elif (result["supervisorLivenessAgeSec"] is None
          or result["supervisorLivenessAgeSec"]
          > SUPERVISOR_LIVENESS_STALE_SEC
          or result["supervisorLivenessAgeSec"] < -5):
        result["supervisorLivenessError"] = (
            f"监督存活供给过期: generatedAt={sl_doc.get('generatedAt')} "
            f"年龄={result['supervisorLivenessAgeSec']}s > "
            f"{SUPERVISOR_LIVENESS_STALE_SEC}s, snapshot_loop 2h 生产步"
            "未推进, 照发旧供给明标不假绿")
    elif any(not r["matchesData"] for r in sl_rows):
        result["supervisorLivenessError"] = (
            "监督存活同源副本与 data 版不一致: "
            + "; ".join(f"{r['out']} generatedAt={r['generatedAt']}"
                        for r in sl_rows))
    if sl_non_object:
        append_error(result, "supervisorLivenessError",
                     "supervisor-liveness-live.json 源形状不对 (非对象, "
                     "合法 JSON 但不是对象), 监督存活读不到不假绿")
    prev_gen = snapshot_generated_at(SNAPSHOT) if SNAPSHOT.exists() else None
    if not CORE_BIN.exists():
        result["error"] = f"console-core 未构建: {CORE_BIN} (backend/core-rust 里 cargo build --release)"
    else:
        snap = run([str(CORE_BIN), "snapshot", str(DATA)], timeout=30)
        result["snapshotStep"] = snap
        if not snap["ok"] or not SNAPSHOT.exists():
            result["error"] = "快照重产失败, 本轮不发布旧快照: " + (snap["err"] or "产物缺失")
        elif not PUBLISH_WEB.exists():
            result["error"] = f"publish_web.py 不在: {PUBLISH_WEB}"
        else:
            pub = run([sys.executable, str(PUBLISH_WEB), "--out", str(PUBLISH_OUT),
                       "--files", "console-snapshot.json"], timeout=60)
            result["publishStep"] = pub
            if not pub["ok"]:
                result["error"] = "发布失败: " + pub["err"]
            elif not PUBLISHED.exists() or sha256(PUBLISHED) != sha256(SNAPSHOT):
                result["error"] = "发布校验失败: public 版与 data 版字节不一致"
            else:
                gen = snapshot_generated_at(PUBLISHED)
                age = age_sec(gen)
                result["generatedAt"] = gen
                result["snapshotAgeSec"] = age
                if age is None or age > FRESH_SEC or age < -5:
                    result["error"] = f"发布校验失败: generatedAt={gen} 年龄={age}s 不在 [-5,{FRESH_SEC}]s, 不是新快照"
                elif prev_gen and not (str(gen) > str(prev_gen)):
                    result["error"] = f"发布校验失败: generatedAt={gen} 未比上轮 {prev_gen} 前进, core 空转冒充"
                else:
                    result["ok"] = True
    if result["ok"]:
        state["failures"] = 0
        state["lastOkAt"] = result["at"]
        state["lastGeneratedAt"] = result.get("generatedAt")
        state["lastError"] = None
    else:
        state["failures"] += 1
        state["lastError"] = result["error"]
        state["lastErrorAt"] = result["at"]
    heartbeat_doc = {
        "schema": "snapshot-loop/v1", "pid": os.getpid(),
        "intervalSec": state.get("intervalSec", DEFAULT_INTERVAL),
        "cycles": state["cycles"], "consecutiveFailures": state["failures"],
        "lastCycleAt": result["at"], "lastOkAt": state.get("lastOkAt"),
        "lastGeneratedAt": state.get("lastGeneratedAt"),
        "lastError": state.get("lastError"), "lastErrorAt": state.get("lastErrorAt"),
        "stale": not result["ok"],
        "degradedCounts": degraded_counts(),
        "healthAt": result.get("healthAt"),
        "healthAgeSec": result.get("healthAgeSec"),
        "healthOuts": result.get("healthOuts"),
        "healthError": result.get("healthError"),
        "botQuotaCheckedAt": result.get("botQuotaCheckedAt"),
        "botQuotaAgeSec": result.get("botQuotaAgeSec"),
        "botQuotaQuotaFetchedAt": result.get("botQuotaQuotaFetchedAt"),
        "botQuotaStale": result.get("botQuotaStale"),
        "botQuotaOuts": result.get("botQuotaOuts"),
        "botQuotaError": result.get("botQuotaError"),
        "botQuotaTruthRefresh": result.get("botQuotaTruthRefresh"),
        "skillRegistryGeneratedAt": result.get("skillRegistryGeneratedAt"),
        "skillRegistryAgeSec": result.get("skillRegistryAgeSec"),
        "skillRegistryState": result.get("skillRegistryState"),
        "skillRegistryByStatus": result.get("skillRegistryByStatus"),
        "skillRegistryEventCount": result.get("skillRegistryEventCount"),
        "skillRegistryDegraded": result.get("skillRegistryDegraded"),
        "skillRegistryDegradedReasons": result.get("skillRegistryDegradedReasons"),
        "skillRegistryResidualCounts": result.get("skillRegistryResidualCounts"),
        "skillRegistryOuts": result.get("skillRegistryOuts"),
        "skillRegistryError": result.get("skillRegistryError"),
        "sanshengGeneratedAt": result.get("sanshengGeneratedAt"),
        "sanshengAgeSec": result.get("sanshengAgeSec"),
        "sanshengOuts": result.get("sanshengOuts"),
        "sanshengError": result.get("sanshengError"),
        "dashboardGeneratedAt": result.get("dashboardGeneratedAt"),
        "dashboardAgeSec": result.get("dashboardAgeSec"),
        "dashboardOuts": result.get("dashboardOuts"),
        "dashboardError": result.get("dashboardError"),
        "realtimeSearchGeneratedAt": result.get("realtimeSearchGeneratedAt"),
        "realtimeSearchAgeSec": result.get("realtimeSearchAgeSec"),
        "realtimeSearchOuts": result.get("realtimeSearchOuts"),
        "realtimeSearchError": result.get("realtimeSearchError"),
        "tasksGeneratedAt": result.get("tasksGeneratedAt"),
        "tasksAgeSec": result.get("tasksAgeSec"),
        "tasksState": result.get("tasksState"),
        "tasksTotal": result.get("tasksTotal"),
        "tasksByStatus": result.get("tasksByStatus"),
        "tasksByMappedStatus": result.get("tasksByMappedStatus"),
        "tasksOuts": result.get("tasksOuts"),
        "tasksError": result.get("tasksError"),
        "advisoryGeneratedAt": result.get("advisoryGeneratedAt"),
        "advisoryAgeSec": result.get("advisoryAgeSec"),
        "advisoryState": result.get("advisoryState"),
        "advisoryOuts": result.get("advisoryOuts"),
        "advisoryError": result.get("advisoryError"),
        "supervisorLivenessGeneratedAt":
            result.get("supervisorLivenessGeneratedAt"),
        "supervisorLivenessAgeSec": result.get("supervisorLivenessAgeSec"),
        "supervisorLivenessState": result.get("supervisorLivenessState"),
        "supervisorLivenessCounts": result.get("supervisorLivenessCounts"),
        "supervisorLivenessOuts": result.get("supervisorLivenessOuts"),
        "supervisorLivenessError": result.get("supervisorLivenessError"),
        "contextGeneratedAt": result.get("contextGeneratedAt"),
        "contextAgeSec": result.get("contextAgeSec"),
        "contextError": result.get("contextError"),
        "snapshot": str(SNAPSHOT), "published": str(PUBLISHED),
    }
    atomic_write_json(HEARTBEAT, heartbeat_doc)
    # 2g) 心跳脱敏投影+同源双发 (加速学习27, 失败明标不连坐快照):
    # 投影只读刚写的心跳文件, 白名单脱敏产 snapshot-loop-public.json
    # (rc=1 是 degraded 明标照发不是崩溃), publish_web 唯一写者双发
    # public 与已存在的 dist; 结果回写心跳 heartbeatProjection*
    # (不在投影白名单, 无递归), 同源旧拷贝不一致/发布失败明标。
    proj_file = DATA / "snapshot-loop-public.json"
    proj_outs = health_outs()
    proj_fresh = False  # 本轮新写才认 state/generatedAt, 旧文件不冒充
    proj_before_mtime = proj_file.stat().st_mtime_ns \
        if proj_file.exists() else None
    if not HEARTBEAT_PROJECTION_REFRESH:
        result["heartbeatProjectionStep"] = {
            "ok": False, "skipped": True,
            "err": "SNAPSHOT_HEARTBEAT_PROJECTION_REFRESH=0 已关投影+发布整步"}
        result["heartbeatProjectionError"] = \
            result["heartbeatProjectionStep"]["err"]
    elif not HEARTBEAT_PROJECTION_PY.exists():
        result["heartbeatProjectionStep"] = {
            "ok": False,
            "err": f"heartbeat_projection.py 不在: {HEARTBEAT_PROJECTION_PY}"}
        result["heartbeatProjectionError"] = \
            result["heartbeatProjectionStep"]["err"]
    else:
        proj = run([sys.executable, str(HEARTBEAT_PROJECTION_PY),
                    "--data-dir", str(DATA)], timeout=60)
        result["heartbeatProjectionProduceStep"] = proj
        # 新鲜度校验 (返工1/5): rc=0/1 还须投影为本轮新写
        # (mtime 推进 + generatedAt 年龄合理), 否则不发旧投影假绿
        proj_age = age_sec(snapshot_generated_at(proj_file)) \
            if proj_file.exists() else None
        proj_fresh = proj_file.exists() and (
            proj_before_mtime is None
            or proj_file.stat().st_mtime_ns != proj_before_mtime) \
            and proj_age is not None and -300 <= proj_age <= 600
        if proj["rc"] not in (0, 1) or not proj_fresh:
            result["heartbeatProjectionStep"] = {
                "ok": False,
                "err": "心跳投影生产失败或非本轮新写不发旧投影: "
                       + (proj["err"] or f"rc={proj['rc']}")}
            result["heartbeatProjectionError"] = \
                result["heartbeatProjectionStep"]["err"]
        elif not PUBLISH_WEB.exists():
            result["heartbeatProjectionStep"] = {
                "ok": False, "err": f"publish_web.py 不在: {PUBLISH_WEB}"}
            result["heartbeatProjectionError"] = \
                result["heartbeatProjectionStep"]["err"]
        else:
            proj_cmd = [sys.executable, str(PUBLISH_WEB)]
            for o in proj_outs:
                proj_cmd += ["--out", str(o)]
            proj_cmd += ["--files", "snapshot-loop-public.json"]
            proj_step = run(proj_cmd, timeout=60,
                            env={**os.environ, "CONSOLE_DATA_DIR": str(DATA)})
            result["heartbeatProjectionStep"] = proj_step
            if not proj_step["ok"]:
                result["heartbeatProjectionError"] = (
                    "心跳投影同源发布失败: "
                    + (proj_step["err"] or f"rc={proj_step['rc']}"))
            elif any(not (o / "snapshot-loop-public.json").exists()
                     or sha256(o / "snapshot-loop-public.json")
                     != sha256(proj_file) for o in proj_outs):
                result["heartbeatProjectionError"] = \
                    "心跳投影同源副本与 data 版不一致"
    proj_doc, _proj_parsed, proj_non_object = load_json_object(proj_file)
    if not proj_fresh:
        proj_doc, proj_non_object = {}, False  # 旧投影不冒充本轮状态
    result["heartbeatProjectionState"] = proj_doc.get("state")
    result["heartbeatProjectionGeneratedAt"] = proj_doc.get("generatedAt")
    if proj_non_object:
        append_error(result, "heartbeatProjectionError",
                     "snapshot-loop-public.json 形状不对 (非对象), "
                     "投影读不到不假绿")
    elif proj_doc.get("state") == "degraded" \
            and not result.get("heartbeatProjectionError"):
        result["heartbeatProjectionError"] = (
            "心跳投影 state=degraded: "
            + reasons_text(proj_doc.get("reasons")))
    heartbeat_doc["heartbeatProjectionState"] = \
        result["heartbeatProjectionState"]
    heartbeat_doc["heartbeatProjectionGeneratedAt"] = \
        result["heartbeatProjectionGeneratedAt"]
    heartbeat_doc["heartbeatProjectionError"] = \
        result.get("heartbeatProjectionError")
    atomic_write_json(HEARTBEAT, heartbeat_doc)
    return result


_lock_fd = None
def acquire_lock():
    """flock 贯穿 watch 生命周期: 拿到才算本实例, 拿不到已有常驻在跑。"""
    global _lock_fd
    DATA.mkdir(parents=True, exist_ok=True)
    fd = os.open(LOCKFILE, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False
    _lock_fd = fd
    return True

def daemon_pid():
    try:
        pid = int(PIDFILE.read_text().strip())
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        if "snapshot_loop.py" in cmd and "--watch" in cmd:
            return pid
    except Exception as _degraded_exc:
        _degraded("snapshot_loop.daemon_pid:847", _degraded_exc)
    return None


def start(interval):
    pid = daemon_pid()
    if pid:
        actual = interval
        try:
            actual = json.loads(HEARTBEAT.read_text()).get("intervalSec", interval)
        except Exception as _degraded_exc:
            _degraded("snapshot_loop.start:858", _degraded_exc)
        return {"loop": "already-running", "pid": pid, "intervalSec": actual}
    DATA.mkdir(parents=True, exist_ok=True)
    log = open(LOGFILE, "ab")
    p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--watch", str(interval)],
                         stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    # 等首轮心跳落盘且 pid 对上, 最多 90s
    first = None
    for _ in range(90):
        if p.poll() is not None:
            break
        try:
            hb = json.loads(HEARTBEAT.read_text())
            if hb.get("pid") == p.pid and hb.get("cycles", 0) >= 1:
                first = hb
                break
        except Exception as _degraded_exc:
            _degraded("snapshot_loop.start:875", _degraded_exc)
        time.sleep(1)
    if first is None and p.poll() is not None:
        existing = daemon_pid()
        if existing and existing != p.pid:
            return {"loop": "already-running", "pid": existing,
                    "err": "并发 start 时 flock 被先到者占, 本实例已退出不双写"}
        return {"loop": "start-failed", "pid": p.pid, "alive": False,
                "firstHeartbeatOk": False, "log": str(LOGFILE)}
    return {"loop": "started", "pid": p.pid, "alive": p.poll() is None,
            "intervalSec": interval, "firstHeartbeat": first,
            "firstHeartbeatOk": bool(first and not first.get("stale")), "log": str(LOGFILE)}


def stop():
    pid = daemon_pid()
    if not pid:
        return {"loop": "not-running"}
    os.kill(pid, signal.SIGTERM)
    for _ in range(200):  # 最多等 20s 真退出, 不确认死亡不删 pidfile 不报停
        if not Path(f"/proc/{pid}").exists():
            PIDFILE.unlink(missing_ok=True)
            return {"loop": "stopped", "pid": pid, "confirmedDead": True}
        time.sleep(0.1)
    return {"loop": "stop-timeout", "pid": pid, "confirmedDead": False,
            "err": "SIGTERM 后 20s 进程仍在, pidfile 保留, 不要再 start 双写"}


def status():
    hb = None
    try:
        hb = json.loads(HEARTBEAT.read_text())
    except Exception as _degraded_exc:
        _degraded("snapshot_loop.status:908", _degraded_exc)
    if not isinstance(hb, dict):
        hb = None  # 心跳合法 JSON 非对象: 当读不到, 不崩 status
    gen = snapshot_generated_at(PUBLISHED) if PUBLISHED.exists() else None
    pid = daemon_pid()
    hb_age = age_sec((hb or {}).get("lastCycleAt"))
    interval = (hb or {}).get("intervalSec", DEFAULT_INTERVAL)
    stale = bool(not pid or hb_age is None or hb_age > 2 * interval or (hb or {}).get("stale"))
    h_rows = []
    for o in health_outs():
        at = None
        try:
            at = json.loads((o / "health-live.json").read_text(
                encoding="utf-8")).get("at")
        except Exception as _degraded_exc:
            _degraded("snapshot_loop.status:923", _degraded_exc)
        h_rows.append({"out": str(o), "at": at, "ageSec": age_sec(at)})
    bq_rows = []
    for o in health_outs():
        at = None
        try:
            at = json.loads((o / "bot-quota-live.json").read_text(
                encoding="utf-8")).get("checkedAt")
        except Exception as _degraded_exc:
            _degraded("snapshot_loop.status:932", _degraded_exc)
        bq_rows.append({"out": str(o), "checkedAt": at, "ageSec": age_sec(at)})
    sr_rows = []
    for o in health_outs():
        gen = None
        try:
            gen = json.loads((o / "skill-registry-live.json").read_text(
                encoding="utf-8")).get("generatedAt")
        except Exception as _degraded_exc:
            _degraded("snapshot_loop.status:941", _degraded_exc)
        sr_rows.append({"out": str(o), "generatedAt": gen, "ageSec": age_sec(gen)})
    tk_rows = []
    for o in health_outs():
        gen = None
        try:
            gen = json.loads((o / "tasks-live.json").read_text(
                encoding="utf-8")).get("generatedAt")
        except Exception as _degraded_exc:
            _degraded("snapshot_loop.status:950", _degraded_exc)
        tk_rows.append({"out": str(o), "generatedAt": gen, "ageSec": age_sec(gen)})
    return {"daemonPid": pid, "heartbeat": hb, "heartbeatAgeSec": hb_age, "stale": stale,
            "healthOuts": h_rows, "botQuotaOuts": bq_rows,
            "skillRegistryOuts": sr_rows, "tasksOuts": tk_rows,
            "publishedGeneratedAt": gen, "publishedAgeSec": age_sec(gen),
            "publishedMatchesData": bool(PUBLISHED.exists() and SNAPSHOT.exists()
                                         and sha256(PUBLISHED) == sha256(SNAPSHOT))}


def watch(interval):
    if not acquire_lock():
        print(json.dumps({"loop": "already-running", "pid": daemon_pid(),
                          "err": "flock 被占, 已有常驻在跑, 本实例退出不双写"}, ensure_ascii=False), flush=True)
        return 1
    PIDFILE.write_text(str(os.getpid()))
    state = {"cycles": 0, "failures": 0, "intervalSec": interval,
             "lastOkAt": None, "lastGeneratedAt": None, "lastError": None, "lastErrorAt": None}
    stop_flag = {"stop": False}
    def _on_signal(*_):
        stop_flag["stop"] = True
        proc = _current.get("proc")
        if proc and proc.poll() is None:
            proc.terminate()
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    while not stop_flag["stop"]:
        result = cycle(state)
        if not result["ok"] or state["cycles"] % 120 == 0:  # 日志只记失败+每小时摘要, 防无限涨
            print(json.dumps(result, ensure_ascii=False), flush=True)
        if stop_flag["stop"]:
            break
        delay = interval if result["ok"] else min(interval * (2 ** min(state["failures"], 4)), MAX_BACKOFF)
        # 分段睡, SIGTERM 能及时停
        end = time.time() + delay
        while not stop_flag["stop"] and time.time() < end:
            time.sleep(min(1, end - time.time()))
    PIDFILE.unlink(missing_ok=True)
    return 0


def selftest():
    """隔离自测: 假 core 写新快照/失败两种, 假 publish 拷贝, 全在临时目录。

    提速 (2026-12-20, 刑部定位 conditional 改法): 原 43 轮 cycle 每轮
    串行约 14-15 个 Python 子进程 (约 603 个, 高负载 529s 且零进度
    像挂死)。现仅 selftest 内 monkeypatch run(): 首轮与中段恢复轮
    全真子进程烟雾 (每步调用点真 fork/exec/env/超时语义至少一轮),
    其余轮假生产者/假 publish/假 core 与真 heartbeat_projection
    脚本进程内 exec 同一脚本文件 (独立命名空间, argv/env 注入,
    SystemExit/异常/stderr 还原 rc/err, finally 恢复
    argv/environ/cwd/sys.path/sys.modules 新增项); 白名单外命令
    (如 shell 假 core) 仍真子进程。断言集不变 (P8 sansheng 步加 1 条至 56 条, P9 dashboard/realtime 步加 2 条至 58 条), 只换执行
    载体不删场景。逐轮 stderr 进度 (动态序号 + checks 动态分母,
    不写死总轮数), 末尾 JSON 不变。验收时限公式: 真子进程数
    (约 31) x 当次单子进程 avg 上界 x 1.5 余量 + 进程内/IO 余量,
    并记录 load; 不写死 180/900s (定位批实测 avg 0.87s/max 2.88s
    时公式约 31x2.88x1.5=134s+余量)。生产 cycle/run 语义未改。
    """
    global DATA, CORE_BIN, PUBLISH_WEB, PUBLISH_OUT, SNAPSHOT, PUBLISHED, HEARTBEAT, LOCKFILE, PIDFILE, CONTEXT_GUARD, CONTEXT_REFRESH, HEALTH_EXTRA_OUTS, BOT_QUOTA_PY, BOT_QUOTA_REFRESH, SKILL_REGISTRY_REFRESH, SANSHENG_REFRESH, DASHBOARD_REFRESH, REALTIME_SEARCH_REFRESH, TASKS_REFRESH, TASKS_LIVE_PY, ADVISORY_REFRESH, ADVISORY_LIVE_PY, SUPERVISOR_LIVENESS_REFRESH, SUPERVISOR_LIVENESS_LIVE_PY, HEARTBEAT_PROJECTION_PY, HEARTBEAT_PROJECTION_REFRESH, run
    checks = []
    def check(name, cond):
        checks.append({"name": name, "ok": bool(cond)})
    saved = (DATA, CORE_BIN, PUBLISH_WEB, PUBLISH_OUT, SNAPSHOT, PUBLISHED, HEARTBEAT, LOCKFILE, PIDFILE, CONTEXT_GUARD, CONTEXT_REFRESH, HEALTH_EXTRA_OUTS, BOT_QUOTA_PY, BOT_QUOTA_REFRESH, SKILL_REGISTRY_REFRESH, SANSHENG_REFRESH, DASHBOARD_REFRESH, REALTIME_SEARCH_REFRESH, TASKS_REFRESH, TASKS_LIVE_PY, ADVISORY_REFRESH, ADVISORY_LIVE_PY, SUPERVISOR_LIVENESS_REFRESH, SUPERVISOR_LIVENESS_LIVE_PY, HEARTBEAT_PROJECTION_PY, HEARTBEAT_PROJECTION_REFRESH, run)
    _t0 = time.time()
    _prog = {"cycle": 0, "real": 0, "inproc": 0, "real_cycles": 0,
             "inproc_enabled": False, "force_real": False, "by_script": {},
             "inproc_by_script": {}}
    _real_cycle = globals()["cycle"]  # 下方 def cycle 为本地遮蔽
    def cycle(state):  # 逐轮 stderr 进度包装 (动态序号/分母, 不写死)
        _prog["cycle"] += 1
        n = _prog["cycle"]
        mode = ("real" if (_prog["force_real"]
                           or not _prog["inproc_enabled"]) else "inproc")
        if mode == "real":
            _prog["real_cycles"] += 1
        print(f"selftest cycle {n} start mode={mode} "
              f"elapsed={time.time() - _t0:.1f}s "
              f"checks={sum(c['ok'] for c in checks)}/{len(checks)} "
              f"subprocess_real={_prog['real']} inproc={_prog['inproc']}",
              file=sys.stderr, flush=True)
        result = _real_cycle(state)
        print(f"selftest cycle {n} done ok={result.get('ok')} "
              f"elapsed={time.time() - _t0:.1f}s "
              f"checks={sum(c['ok'] for c in checks)}/{len(checks)} "
              f"subprocess_real={_prog['real']} inproc={_prog['inproc']}",
              file=sys.stderr, flush=True)
        return result
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        DATA, PUBLISH_OUT = td / "data", td / "public"
        dist_out = td / "dist"
        DATA.mkdir(); PUBLISH_OUT.mkdir(); dist_out.mkdir()
        HEALTH_EXTRA_OUTS = [dist_out]
        SNAPSHOT, PUBLISHED = DATA / "console-snapshot.json", PUBLISH_OUT / "console-snapshot.json"
        HEARTBEAT = DATA / "snapshot-loop-live.json"
        LOCKFILE, PIDFILE = DATA / ".snapshot-loop.lock", DATA / ".snapshot-loop.pid"
        fake_core = td / "fake-core"
        fake_core.write_text("#!/usr/bin/env python3\nimport json,sys\nfrom datetime import datetime,timezone\n"
                             "from pathlib import Path\n"
                             "Path(sys.argv[2],'console-snapshot.json').write_text(json.dumps("
                             "{'generatedAt':datetime.now(timezone.utc).isoformat(),'working':{'activeWorking':3}}))\n")
        fake_core.chmod(0o755)
        fake_pub = td / "fake-publish.py"
        (DATA / "health-live.json").write_text(json.dumps({
            "schema": "console-health/v1",
            "at": datetime.now(timezone.utc).isoformat(),
            "baseOk": True, "goalAutorun": {"blocked": True}}))
        fake_pub.write_text("import shutil,sys,pathlib\n"
                            "if '--files' not in sys.argv: sys.exit(1)  # 模拟默认多份缺文件连坐\n"
                            "outs=[pathlib.Path(sys.argv[i+1]) for i,a in enumerate(sys.argv) if a=='--out']\n"
                            "name=sys.argv[sys.argv.index('--files')+1]\n"
                            f"[shutil.copy({str(DATA)!r}+'/'+name, o/name) for o in outs]\n")
        CORE_BIN, PUBLISH_WEB = fake_core, fake_pub
        # 假水位刷新: 按 CONSOLE_DATA_DIR 写 context-live.json
        fake_guard = td / "fake-context-guard.py"
        fake_guard.write_text("import json,os,sys\n"
                              "from datetime import datetime,timezone\n"
                              "from pathlib import Path\n"
                              "assert '--read-only' in sys.argv\n"
                              "Path(os.environ['CONSOLE_DATA_DIR'],'context-live.json').write_text(json.dumps("
                              "{'generatedAt':datetime.now(timezone.utc).isoformat(),'sessions':[{'agent':'opencode','contextTokens':1}]}))\n")
        CONTEXT_GUARD, CONTEXT_REFRESH = fake_guard, True
        # 假席位额度重算: 按 CONSOLE_DATA_DIR 写 bot-quota-live.json
        fake_bq = td / "fake-bot-quota.py"
        fake_bq.write_text("import json,os\n"
                           "from datetime import datetime,timezone\n"
                           "from pathlib import Path\n"
                           "Path(os.environ['CONSOLE_DATA_DIR'],'bot-quota-live.json').write_text(json.dumps("
                           "{'checkedAt':datetime.now(timezone.utc).isoformat(),"
                           "'quotaFetchedAt':'2026-01-01T00:00:00+00:00','stale':False,'seats':[]}))\n")
        BOT_QUOTA_PY, BOT_QUOTA_REFRESH = fake_bq, True
        SKILL_REGISTRY_REFRESH = True
        (DATA / "skill-registry-live.json").write_text(json.dumps({
            "schema": "console-skill-registry/v1",
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "state": "ok", "total": 22, "eventCount": 60,
            "degraded": False, "degradedReasons": [],
            "residualCounts": {"legacy": 0, "noncanonical": 0, "homeResidual": 0, "unbound": 0, "invalid": 0, "orphan": 0},
            "byStatus": {"候选": 8, "试用": 0, "正式": 14, "观察": 0, "归档": 0}}))
        SANSHENG_REFRESH = True
        (DATA / "sansheng-live.json").write_text(json.dumps({
            "schema": "console-sansheng/v1",
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "staleAfterSec": 600, "roles": [], "departments": [],
            "stages": [], "tasks": [], "rejections": [], "patrol": []}))
        DASHBOARD_REFRESH = True
        (DATA / "dashboard-live.json").write_text(json.dumps({
            "schema": "console-dashboard/v1",
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "scanComplete": True, "workspaces": []}))
        REALTIME_SEARCH_REFRESH = True
        (DATA / "realtime-search-live.json").write_text(json.dumps({
            "schema": "console-realtime-search/v1",
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "sources": [], "events": []}))
        TASKS_REFRESH = True
        # 假任务生产: 按 CONSOLE_DATA_DIR 写 tasks-live.json (2e 生产步)
        fake_tasks = td / "fake-tasks-live.py"
        fake_tasks.write_text("import json,os\n"
                              "from datetime import datetime,timezone\n"
                              "from pathlib import Path\n"
                              "Path(os.environ['CONSOLE_DATA_DIR'],'tasks-live.json').write_text(json.dumps("
                              "{'schema':'console-tasks/v1',"
                              "'generatedAt':datetime.now(timezone.utc).isoformat(),"
                              "'state':'ok','total':31,"
                              "'byStatus':{'阻塞':16,'完成':11,'待派':4},"
                              "'byMappedStatus':{'BLOCKED':16,'DONE':11,'READY':4},'tasks':[]}))\n")
        TASKS_LIVE_PY = fake_tasks
        ADVISORY_REFRESH = True
        # 假 advisory 生产: 按 --data-dir 写 advisory-live.json (2f 步)
        fake_adv = td / "fake-advisory-live.py"
        fake_adv.write_text("import json,sys\n"
                            "from datetime import datetime,timezone\n"
                            "from pathlib import Path\n"
                            "d=Path(sys.argv[sys.argv.index('--data-dir')+1])\n"
                            "(d/'advisory-live.json').write_text(json.dumps("
                            "{'schema':'advisory-live/v1',"
                            "'generatedAt':datetime.now(timezone.utc).isoformat(),"
                            "'state':'ok','degraded':False,'reasons':[]}))\n")
        ADVISORY_LIVE_PY = fake_adv
        SUPERVISOR_LIVENESS_REFRESH = True
        # 假监督存活生产: 按 --data-dir 写 supervisor-liveness-live.json (2h 步)
        fake_sl = td / "fake-supervisor-liveness-live.py"
        fake_sl.write_text("import json,sys\n"
                           "from datetime import datetime,timezone\n"
                           "from pathlib import Path\n"
                           "d=Path(sys.argv[sys.argv.index('--data-dir')+1])\n"
                           "(d/'supervisor-liveness-live.json').write_text(json.dumps("
                           "{'schema':'supervisor-liveness-live/v1',"
                           "'generatedAt':datetime.now(timezone.utc).isoformat(),"
                           "'state':'ok','degraded':False,'reasons':[],"
                           "'counts':{'members':0,'suspected_stuck':0,'ok':0,'unknown':0},'members':[]}))\n")
        SUPERVISOR_LIVENESS_LIVE_PY = fake_sl
        # 心跳投影用真脚本 (只读临时心跳, 白名单脱敏, 2g 步)
        HEARTBEAT_PROJECTION_PY = REPO / "scripts/heartbeat_projection.py"
        HEARTBEAT_PROJECTION_REFRESH = True
        # 进程内直调包装: 只认临时目录内假脚本与真投影脚本,
        # 白名单外 (shell 假 core 等) 一律真子进程不冒充。
        import contextlib as _ctx
        import io as _io
        import traceback as _tb
        _real_run = saved[-1]
        def _inproc_script(cmd):
            if not cmd:
                return None
            if cmd[0] == sys.executable and len(cmd) > 1:
                script = Path(cmd[1])
            else:
                script = Path(cmd[0])
            try:
                script = script.resolve()
            except Exception:
                return None
            if not script.is_file():
                return None
            if script != HEARTBEAT_PROJECTION_PY.resolve() \
                    and td.resolve() not in script.parents:
                return None
            try:
                first = script.read_text(encoding="utf-8").splitlines()[0]
            except Exception:
                return None
            if script.suffix != ".py" and "python" not in first:
                return None  # shell 假 core 等非 Python 走真子进程
            return script
        def _exec_inproc(script, cmd, env):
            t0 = time.time()
            argv = ([str(script)] + list(cmd[2:])
                    if cmd[0] == sys.executable else list(cmd))
            out_io, err_io = _io.StringIO(), _io.StringIO()
            saved_argv, saved_env = sys.argv, dict(os.environ)
            saved_cwd, saved_path = os.getcwd(), list(sys.path)
            saved_modules = set(sys.modules)
            rc = 0
            try:
                sys.argv = argv
                if env is not None:
                    os.environ.clear()
                    os.environ.update(env)
                with _ctx.redirect_stdout(out_io), \
                        _ctx.redirect_stderr(err_io):
                    exec(compile(script.read_text(encoding="utf-8"),
                                 str(script), "exec"),
                         {"__name__": "__main__", "__file__": str(script),
                          "__builtins__": __builtins__})
            except SystemExit as e:
                if e.code is None:
                    rc = 0
                elif isinstance(e.code, int):
                    rc = e.code
                else:
                    rc = 1
                    err_io.write(str(e.code) + "\n")
            except BaseException:
                rc = 1
                err_io.write(_tb.format_exc())
            finally:
                sys.argv = saved_argv
                os.environ.clear()
                os.environ.update(saved_env)
                os.chdir(saved_cwd)
                sys.path[:] = saved_path
                for _m in set(sys.modules) - saved_modules:
                    del sys.modules[_m]
            out, err = out_io.getvalue(), err_io.getvalue()
            return {"ok": rc == 0, "rc": rc,
                    "sec": round(time.time() - t0, 2),
                    "err": "" if rc == 0
                           else (err or out or "").strip()[-400:]}
        def _selftest_run(cmd, timeout, env=None):
            script = _inproc_script(cmd)
            name = (script.name if script is not None
                    else Path(cmd[1] if len(cmd) > 1
                              and cmd[0] == sys.executable
                              else cmd[0]).name)
            if not _prog["inproc_enabled"] or _prog["force_real"] \
                    or script is None:
                _prog["real"] += 1
                _prog["by_script"][name] = \
                    _prog["by_script"].get(name, 0) + 1
                return _real_run(cmd, timeout, env=env)
            _prog["inproc"] += 1
            _prog["inproc_by_script"][name] = \
                _prog["inproc_by_script"].get(name, 0) + 1
            return _exec_inproc(script, cmd, env)
        run = _selftest_run
        state = {"cycles": 0, "failures": 0, "intervalSec": 30}
        r1 = cycle(state)  # 首轮全真子进程烟雾 (每步调用点真跑)
        _prog["inproc_enabled"] = True
        check("正常轮 ok 且发布字节一致(缺其它文件不连坐)", r1["ok"] and sha256(PUBLISHED) == sha256(SNAPSHOT))
        check("水位步先刷且年龄进心跳", r1["contextStep"]["ok"] and r1["contextGeneratedAt"]
              and r1["contextAgeSec"] is not None and r1["contextAgeSec"] < 60
              and json.loads(HEARTBEAT.read_text())["contextGeneratedAt"] == r1["contextGeneratedAt"]
              and not r1.get("contextError"))
        check("心跳 lastOk 落盘", json.loads(HEARTBEAT.read_text())["lastOkAt"] is not None)
        check("health每轮发布同源且年龄进心跳",
              r1["healthStep"]["ok"] and (PUBLISH_OUT / "health-live.json").exists()
              and r1["healthAgeSec"] is not None and r1["healthAgeSec"] < 60
              and json.loads(HEARTBEAT.read_text())["healthAt"] == r1["healthAt"]
              and not r1.get("healthError"))
        check("health每轮同源双发dist且心跳逐目录明标",
              (dist_out / "health-live.json").read_bytes()
              == (PUBLISH_OUT / "health-live.json").read_bytes()
              and [r["out"] for r in r1["healthOuts"]]
                  == [str(PUBLISH_OUT), str(dist_out)]
              and len({r["at"] for r in r1["healthOuts"]}) == 1
              and json.loads(HEARTBEAT.read_text())["healthOuts"]
                  == r1["healthOuts"])
        check("bot-quota每轮重算同源双发且心跳逐目录明标",
              r1["botQuotaStep"]["ok"] and r1["botQuotaPublishStep"]["ok"]
              and (PUBLISH_OUT / "bot-quota-live.json").read_bytes()
                  == (DATA / "bot-quota-live.json").read_bytes()
              and (dist_out / "bot-quota-live.json").read_bytes()
                  == (DATA / "bot-quota-live.json").read_bytes()
              and r1["botQuotaAgeSec"] is not None and r1["botQuotaAgeSec"] < 60
              and all(r["matchesData"] for r in r1["botQuotaOuts"])
              and json.loads(HEARTBEAT.read_text())["botQuotaCheckedAt"]
                  == r1["botQuotaCheckedAt"]
              and not r1.get("botQuotaError"))
        check("skill-registry每轮同源双发且心跳透传",
              r1["skillRegistryStep"]["ok"]
              and (PUBLISH_OUT / "skill-registry-live.json").read_bytes()
                  == (DATA / "skill-registry-live.json").read_bytes()
              and (dist_out / "skill-registry-live.json").read_bytes()
                  == (DATA / "skill-registry-live.json").read_bytes()
              and all(r["matchesData"] for r in r1["skillRegistryOuts"])
              and r1["skillRegistryAgeSec"] is not None and r1["skillRegistryAgeSec"] < 60
              and r1["skillRegistryByStatus"]["正式"] == 14
              and r1["skillRegistryEventCount"] == 60
              and json.loads(HEARTBEAT.read_text())["skillRegistryGeneratedAt"]
                  == r1["skillRegistryGeneratedAt"]
              and r1["skillRegistryDegraded"] is False
              and r1["skillRegistryDegradedReasons"] == []
              and all(v == 0 for v in r1["skillRegistryResidualCounts"].values())
              and json.loads(HEARTBEAT.read_text())["skillRegistryDegraded"] is False
              and not r1.get("skillRegistryError"))
        check("sansheng每轮同源双发且心跳透传 (P8)",
              r1["sanshengStep"]["ok"]
              and (PUBLISH_OUT / "sansheng-live.json").read_bytes()
                  == (DATA / "sansheng-live.json").read_bytes()
              and (dist_out / "sansheng-live.json").read_bytes()
                  == (DATA / "sansheng-live.json").read_bytes()
              and all(r["matchesData"] for r in r1["sanshengOuts"])
              and r1["sanshengAgeSec"] is not None and r1["sanshengAgeSec"] < 60
              and json.loads(HEARTBEAT.read_text())["sanshengGeneratedAt"]
                  == r1["sanshengGeneratedAt"]
              and not r1.get("sanshengError"))
        check("dashboard每轮同源双发且心跳透传 (P9)",
              r1["dashboardStep"]["ok"]
              and (PUBLISH_OUT / "dashboard-live.json").read_bytes()
                  == (DATA / "dashboard-live.json").read_bytes()
              and (dist_out / "dashboard-live.json").read_bytes()
                  == (DATA / "dashboard-live.json").read_bytes()
              and all(r["matchesData"] for r in r1["dashboardOuts"])
              and r1["dashboardAgeSec"] is not None and r1["dashboardAgeSec"] < 60
              and json.loads(HEARTBEAT.read_text())["dashboardGeneratedAt"]
                  == r1["dashboardGeneratedAt"]
              and not r1.get("dashboardError"))
        check("realtime-search每轮同源双发且心跳透传 (P9)",
              r1["realtimeSearchStep"]["ok"]
              and (PUBLISH_OUT / "realtime-search-live.json").read_bytes()
                  == (DATA / "realtime-search-live.json").read_bytes()
              and (dist_out / "realtime-search-live.json").read_bytes()
                  == (DATA / "realtime-search-live.json").read_bytes()
              and all(r["matchesData"] for r in r1["realtimeSearchOuts"])
              and r1["realtimeSearchAgeSec"] is not None and r1["realtimeSearchAgeSec"] < 60
              and json.loads(HEARTBEAT.read_text())["realtimeSearchGeneratedAt"]
                  == r1["realtimeSearchGeneratedAt"]
              and not r1.get("realtimeSearchError"))
        # 源缺失: 快照照常发布, skillRegistryError 明标不假绿
        (DATA / "skill-registry-live.json").unlink()
        r1d = cycle(state)
        check("skill-registry源缺失不连坐且明标",
              r1d["ok"] and not r1d["skillRegistryStep"]["ok"]
              and "源缺失" in (r1d.get("skillRegistryError") or "")
              and r1d["skillRegistryDegraded"] is None
              and r1d["skillRegistryDegradedReasons"] == []
              and r1d["skillRegistryResidualCounts"] is None
              and json.loads(HEARTBEAT.read_text())["skillRegistryDegraded"] is None
              and json.loads(HEARTBEAT.read_text())["skillRegistryError"])
        # 源过期: 照发同源但明标过期
        (DATA / "skill-registry-live.json").write_text(json.dumps({
            "schema": "console-skill-registry/v1",
            "generatedAt": "1970-01-01T00:00:00+00:00",
            "state": "ok", "total": 22, "eventCount": 60,
            "degraded": True, "degradedReasons": ["无哈希旧条目1条"],
            "residualCounts": {"legacy": 0, "noncanonical": 0,
                               "homeResidual": 0, "unbound": 1,
                               "invalid": 0, "orphan": 0},
            "byStatus": {"候选": 8, "试用": 0, "正式": 14, "观察": 0, "归档": 0}}))
        r1e = cycle(state)
        check("skill-registry源过期明标不假绿",
              r1e["ok"] and r1e["skillRegistryStep"]["ok"]
              and "供给过期" in (r1e.get("skillRegistryError") or "")
              and r1e["skillRegistryDegraded"] is True
              and "degraded=true" in (r1e.get("skillRegistryError") or "")
              and "不背书" in (r1e.get("skillRegistryError") or "")
              and all(r["matchesData"] for r in r1e["skillRegistryOuts"]))
        def sr_write(**kw):
            doc = {"schema": "console-skill-registry/v1",
                   "generatedAt": datetime.now(timezone.utc).isoformat(),
                   "state": "ok", "total": 22, "eventCount": 60,
                   "byStatus": {"候选": 8, "试用": 0, "正式": 14,
                                "观察": 0, "归档": 0}}
            for k, v in kw.items():
                if v is None and k in ("schema", "state"):
                    doc.pop(k, None)  # 自测缺失形: 删键而非写 null
                else:
                    doc[k] = v
            (DATA / "skill-registry-live.json").write_text(json.dumps(doc))
        sr_counts = lambda **kw: {**{k: 0 for k in SKILL_RESIDUAL_KEYS}, **kw}
        # degraded=true: 三字段透传+error 明标不背书, 快照 ok 不连坐
        sr_write(degraded=True, degradedReasons=["legacy绝对证据2条"],
                 residualCounts=sr_counts(legacy=2))
        r1t = cycle(state)
        check("skill-registry degraded=true透传且明标不连坐",
              r1t["ok"] and r1t["skillRegistryStep"]["ok"]
              and r1t["skillRegistryDegraded"] is True
              and r1t["skillRegistryDegradedReasons"] == ["legacy绝对证据2条"]
              and r1t["skillRegistryResidualCounts"]["legacy"] == 2
              and "degraded=true" in (r1t.get("skillRegistryError") or "")
              and "不背书" in (r1t.get("skillRegistryError") or "")
              and json.loads(HEARTBEAT.read_text())["skillRegistryDegraded"] is True
              and json.loads(HEARTBEAT.read_text())["skillRegistryResidualCounts"]["legacy"] == 2)
        # degraded=null (ok 态源明示未知): null 透传+未知明标不假绿
        sr_write(degraded=None, degradedReasons=[], residualCounts=None)
        r1n = cycle(state)
        check("skill-registry degraded=null未知明标不假绿",
              r1n["ok"] and r1n["skillRegistryDegraded"] is None
              and r1n["skillRegistryResidualCounts"] is None
              and "降级状态未知" in (r1n.get("skillRegistryError") or ""))
        # 畸形: degraded 字符串冒充/reasons 含非字符串/counts 缺键
        sr_write(degraded="false", degradedReasons=[1],
                 residualCounts={"legacy": 0})
        r1m = cycle(state)
        check("skill-registry degraded畸形归一null不假绿",
              r1m["ok"] and r1m["skillRegistryDegraded"] is None
              and r1m["skillRegistryDegradedReasons"] == []
              and r1m["skillRegistryResidualCounts"] is None
              and "降级状态未知" in (r1m.get("skillRegistryError") or ""))
        # 跨字段矛盾: false 却有残余 -> null, 合格 reasons/counts 照透传
        sr_write(degraded=False, degradedReasons=["无哈希旧条目1条"],
                 residualCounts=sr_counts(unbound=1))
        r1x = cycle(state)
        check("skill-registry degraded矛盾归一null保留证据",
              r1x["ok"] and r1x["skillRegistryDegraded"] is None
              and r1x["skillRegistryDegradedReasons"] == ["无哈希旧条目1条"]
              and r1x["skillRegistryResidualCounts"]["unbound"] == 1
              and "降级状态未知" in (r1x.get("skillRegistryError") or ""))
        # bool 冒充 counts 整数 -> 畸形 null
        sr_write(degraded=False, degradedReasons=[],
                 residualCounts=sr_counts(legacy=True))
        r1y = cycle(state)
        check("skill-registry counts布尔冒充归一null",
              r1y["ok"] and r1y["skillRegistryDegraded"] is None
              and r1y["skillRegistryResidualCounts"] is None)
        # 返工条件1: 合法 JSON 非对象三形 cycle 不崩、心跳落盘、
        # degraded=null+[]+null、error 明标非对象、快照 ok 不连坐
        for sr_raw in ("[]", "null", '"x"'):
            (DATA / "skill-registry-live.json").write_text(sr_raw)
            r1z = cycle(state)
            check(f"skill-registry源非对象{sr_raw}不崩明标不连坐",
                  r1z["ok"] and r1z["skillRegistryDegraded"] is None
                  and r1z["skillRegistryDegradedReasons"] == []
                  and r1z["skillRegistryResidualCounts"] is None
                  and "非对象" in (r1z.get("skillRegistryError") or "")
                  and "无 generatedAt" in (r1z.get("skillRegistryError") or "")
                  and json.loads(HEARTBEAT.read_text())["skillRegistryDegraded"] is None
                  and "非对象" in (json.loads(HEARTBEAT.read_text())
                                    .get("skillRegistryError") or ""))
        # 返工条件2: schema 错/缺 + 干净 false 不背书假绿
        for sr_schema in ("console-skill-registry/v2", None):
            sr_write(schema=sr_schema, degraded=False, degradedReasons=[],
                     residualCounts=sr_counts())
            r1s = cycle(state)
            check(f"skill-registry schema{sr_schema or '缺失'}归一null明标",
                  r1s["ok"] and r1s["skillRegistryDegraded"] is None
                  and r1s["skillRegistryDegradedReasons"] == []
                  and r1s["skillRegistryResidualCounts"] is None
                  and "schema=" in (r1s.get("skillRegistryError") or "")
                  and json.loads(HEARTBEAT.read_text())["skillRegistryDegraded"] is None)
        # schema 错+过期: 两错误并存追加不覆盖
        sr_write(schema="bad", generatedAt="1970-01-01T00:00:00+00:00",
                 degraded=False, degradedReasons=[],
                 residualCounts=sr_counts())
        r1so = cycle(state)
        check("skill-registry schema错与过期并存明标",
              r1so["ok"] and r1so["skillRegistryDegraded"] is None
              and "供给过期" in (r1so.get("skillRegistryError") or "")
              and "schema=" in (r1so.get("skillRegistryError") or ""))
        # 返工条件2: state 缺失/未知且新鲜, error 明标 state
        for sr_state in (None, "weird"):
            sr_write(state=sr_state, degraded=False, degradedReasons=[],
                     residualCounts=sr_counts())
            r1w = cycle(state)
            check(f"skill-registry state{sr_state or '缺失'}归一null明标",
                  r1w["ok"] and r1w["skillRegistryDegraded"] is None
                  and r1w["skillRegistryDegradedReasons"] == []
                  and r1w["skillRegistryResidualCounts"] is None
                  and "state=" in (r1w.get("skillRegistryError") or ""))
        # 返工条件2: counts 超安全整数畸形, 合格 reasons 照透传
        sr_write(degraded=True, degradedReasons=["legacy残余"],
                 residualCounts=sr_counts(legacy=2 ** 60))
        r1h = cycle(state)
        check("skill-registry counts超安全整数归一null保留reasons",
              r1h["ok"] and r1h["skillRegistryDegraded"] is None
              and r1h["skillRegistryDegradedReasons"] == ["legacy残余"]
              and r1h["skillRegistryResidualCounts"] is None
              and "超安全整数" in (r1h.get("skillRegistryError") or ""))
        # 边界: 恰 2^53-1 合法 true 透传, 2^53 非法归一 null
        sr_write(degraded=True, degradedReasons=["legacy残余"],
                 residualCounts=sr_counts(legacy=SKILL_RESIDUAL_MAX))
        r1b = cycle(state)
        check("skill-registry counts恰安全整数上界true透传",
              r1b["ok"] and r1b["skillRegistryDegraded"] is True
              and r1b["skillRegistryResidualCounts"]["legacy"]
                  == SKILL_RESIDUAL_MAX)
        sr_write(degraded=True, degradedReasons=["legacy残余"],
                 residualCounts=sr_counts(legacy=SKILL_RESIDUAL_MAX + 1))
        r1b2 = cycle(state)
        check("skill-registry counts超上界一归一null",
              r1b2["ok"] and r1b2["skillRegistryDegraded"] is None
              and r1b2["skillRegistryResidualCounts"] is None
              and "超安全整数" in (r1b2.get("skillRegistryError") or ""))
        # error/unregistered 正确 schema 既定 null 不变:
        # error 即使 degraded=true 恒 null+[]+null 且 state 明标;
        # unregistered 新鲜恒 null 且无形状噪声错误
        sr_write(state="error", reason="账本重放损坏", degraded=True,
                 degradedReasons=["legacy残余"],
                 residualCounts=sr_counts(legacy=1))
        r1er = cycle(state)
        check("skill-registry state=error恒null明标不变",
              r1er["ok"] and r1er["skillRegistryDegraded"] is None
              and r1er["skillRegistryDegradedReasons"] == []
              and r1er["skillRegistryResidualCounts"] is None
              and "state=error" in (r1er.get("skillRegistryError") or "")
              and "形状不对" not in (r1er.get("skillRegistryError") or ""))
        sr_write(state="unregistered", degraded=False, degradedReasons=[],
                 residualCounts=sr_counts())
        r1un = cycle(state)
        check("skill-registry state=unregistered恒null无噪声",
              r1un["ok"] and r1un["skillRegistryDegraded"] is None
              and r1un["skillRegistryDegradedReasons"] == []
              and r1un["skillRegistryResidualCounts"] is None
              and not r1un.get("skillRegistryError"))
        # 恢复 false 干净源, 后续步不受影响
        sr_write(degraded=False, degradedReasons=[],
                 residualCounts=sr_counts())
        check("tasks每轮生产+同源双发且心跳透传",
              r1["tasksProduceStep"]["ok"] and r1["tasksStep"]["ok"]
              and (PUBLISH_OUT / "tasks-live.json").read_bytes()
                  == (DATA / "tasks-live.json").read_bytes()
              and (dist_out / "tasks-live.json").read_bytes()
                  == (DATA / "tasks-live.json").read_bytes()
              and all(r["matchesData"] for r in r1["tasksOuts"])
              and r1["tasksAgeSec"] is not None and r1["tasksAgeSec"] < 60
              and r1["tasksTotal"] == 31
              and r1["tasksByStatus"]["阻塞"] == 16
              and json.loads(HEARTBEAT.read_text())["tasksTotal"] == 31
              and not r1.get("tasksError"))
        check("advisory节流生产+同源双发且心跳透传",
              r1["advisoryProduceStep"]["ok"] and r1["advisoryStep"]["ok"]
              and (PUBLISH_OUT / "advisory-live.json").read_bytes()
                  == (DATA / "advisory-live.json").read_bytes()
              and (dist_out / "advisory-live.json").read_bytes()
                  == (DATA / "advisory-live.json").read_bytes()
              and all(r["matchesData"] for r in r1["advisoryOuts"])
              and r1["advisoryState"] == "ok"
              and json.loads(HEARTBEAT.read_text())["advisoryState"] == "ok"
              and not r1.get("advisoryError"))
        check("supervisor-liveness每轮生产+同源双发且心跳透传",
              r1["supervisorLivenessProduceStep"]["ok"]
              and r1["supervisorLivenessStep"]["ok"]
              and (PUBLISH_OUT / "supervisor-liveness-live.json").read_bytes()
                  == (DATA / "supervisor-liveness-live.json").read_bytes()
              and (dist_out / "supervisor-liveness-live.json").read_bytes()
                  == (DATA / "supervisor-liveness-live.json").read_bytes()
              and all(r["matchesData"] for r in r1["supervisorLivenessOuts"])
              and r1["supervisorLivenessState"] == "ok"
              and r1["supervisorLivenessCounts"]["members"] == 0
              and json.loads(HEARTBEAT.read_text())["supervisorLivenessState"] == "ok"
              and not r1.get("supervisorLivenessError"))
        proj_pub = PUBLISH_OUT / "snapshot-loop-public.json"
        proj_text = proj_pub.read_text(encoding="utf-8") \
            if proj_pub.exists() else ""
        if not r1["heartbeatProjectionStep"].get("ok"):
            print("心跳投影步诊断:", r1.get("heartbeatProjectionProduceStep"),
                  r1["heartbeatProjectionStep"],
                  r1.get("heartbeatProjectionError"), file=sys.stderr)
        check("心跳投影生成+双发字节一致+无绝对路径无pid",
              r1["heartbeatProjectionStep"]["ok"]
              and proj_pub.read_bytes()
                  == (DATA / "snapshot-loop-public.json").read_bytes()
              and (dist_out / "snapshot-loop-public.json").read_bytes()
                  == proj_pub.read_bytes()
              and "/home/" not in proj_text and str(td) not in proj_text
              and '"pid"' not in proj_text and "Outs" not in proj_text
              and json.loads(proj_text)["schema"]
                  == "snapshot-loop-public/v1"
              and r1["heartbeatProjectionState"]
                  == json.loads(proj_text)["state"]
              and json.loads(HEARTBEAT.read_text())[
                      "heartbeatProjectionState"]
                  == r1["heartbeatProjectionState"])
        check("advisory节流窗内只双发不重产",
              r1d["advisoryProduceStep"].get("skipped")
              and r1d["advisoryStep"]["ok"]
              and all(r["matchesData"] for r in r1d["advisoryOuts"]))
        # 源缺失: 本步生产补上, 不再靠外部 loop (返工核心)
        (DATA / "tasks-live.json").unlink()
        (PUBLISH_OUT / "tasks-live.json").unlink()
        (dist_out / "tasks-live.json").unlink()
        r1f = cycle(state)
        check("tasks源缺失本步生产补上不连坐",
              r1f["ok"] and r1f["tasksProduceStep"]["ok"] and r1f["tasksStep"]["ok"]
              and (DATA / "tasks-live.json").exists()
              and all(r["matchesData"] for r in r1f["tasksOuts"])
              and not r1f.get("tasksError"))
        # 生产失败+旧供给过期: 照发同源, tasksError 双明标不假绿
        bad_tasks = td / "bad-tasks-live.py"
        bad_tasks.write_text("import sys; print('boom', file=sys.stderr); sys.exit(3)\n")
        TASKS_LIVE_PY = bad_tasks
        (DATA / "tasks-live.json").write_text(json.dumps({
            "schema": "console-tasks/v1",
            "generatedAt": "1970-01-01T00:00:00+00:00",
            "state": "ok", "total": 31, "byStatus": {}, "tasks": []}))
        r1g = cycle(state)
        check("tasks生产失败照发旧供给且过期明标",
              r1g["ok"] and not r1g["tasksProduceStep"]["ok"] and r1g["tasksStep"]["ok"]
              and "生产失败" in (r1g.get("tasksError") or "")
              and "旧供给已过期" in (r1g.get("tasksError") or "")
              and all(r["matchesData"] for r in r1g["tasksOuts"])
              and json.loads(HEARTBEAT.read_text())["tasksError"] == r1g["tasksError"])
        # 生产失败+无旧供给: 明标源缺失不发布不连坐
        (DATA / "tasks-live.json").unlink()
        r1g2 = cycle(state)
        check("tasks生产失败且无旧供给明标不连坐",
              r1g2["ok"] and not r1g2["tasksStep"]["ok"]
              and "生产失败" in (r1g2.get("tasksError") or "")
              and "源缺失" in (r1g2.get("tasksError") or ""))
        # 生产产出 state=error: 照发同源但明标账本损坏原因
        err_tasks = td / "err-tasks-live.py"
        err_tasks.write_text("import json,os\n"
                             "from datetime import datetime,timezone\n"
                             "from pathlib import Path\n"
                             "Path(os.environ['CONSOLE_DATA_DIR'],'tasks-live.json').write_text(json.dumps("
                             "{'schema':'console-tasks/v1',"
                             "'generatedAt':datetime.now(timezone.utc).isoformat(),"
                             "'state':'error','total':None,'tasks':[],'reason':'账本指纹不符'}))\n")
        TASKS_LIVE_PY = err_tasks
        r1h = cycle(state)
        check("tasks源error明标不假绿",
              r1h["ok"] and r1h["tasksProduceStep"]["ok"] and r1h["tasksStep"]["ok"]
              and "state=error" in (r1h.get("tasksError") or "")
              and "指纹不符" in (r1h.get("tasksError") or ""))
        # SNAPSHOT_TASKS_REFRESH=0 关整步: 生产+发布都不跑, 明标已关
        TASKS_LIVE_PY = fake_tasks
        TASKS_REFRESH = False
        before_tasks = (DATA / "tasks-live.json").read_bytes()
        r1i = cycle(state)
        check("tasks关整步不生产不发布且明标",
              r1i["ok"] and r1i["tasksProduceStep"].get("skipped")
              and r1i["tasksStep"].get("skipped")
              and "SNAPSHOT_TASKS_REFRESH=0" in (r1i.get("tasksError") or "")
              and (DATA / "tasks-live.json").read_bytes() == before_tasks)
        TASKS_REFRESH = True
        _prog["force_real"] = True  # 中段恢复轮全真子进程复烟雾
        r1j = cycle(state)
        _prog["force_real"] = False
        check("tasks恢复生产后供给回正",
              r1j["ok"] and r1j["tasksProduceStep"]["ok"]
              and r1j["tasksTotal"] == 31 and not r1j.get("tasksError"))
        # 同型非对象残余 (加速学习26): 生产者产合法 JSON 非对象,
        # cycle 不崩、心跳落盘、对应 Error 明标形状、不连坐 ok
        for _form in ("[]", "null"):
            _bad = td / "nonobj-bq.py"
            _bad.write_text("import os,pathlib\n"
                            "pathlib.Path(os.environ['CONSOLE_DATA_DIR'],"
                            f"'bot-quota-live.json').write_text({_form!r})\n")
            BOT_QUOTA_PY = _bad
            _r = cycle(state)
            check(f"bot-quota源非对象{_form}不崩明标不假绿",
                  _r["ok"] and _r["botQuotaCheckedAt"] is None
                  and _r["botQuotaStale"] is None
                  and "非对象" in (_r.get("botQuotaError") or "")
                  and "非对象" in (json.loads(HEARTBEAT.read_text())
                                   .get("botQuotaError") or ""))
        BOT_QUOTA_PY = fake_bq
        _bad_tk = td / "nonobj-tasks.py"
        _bad_tk.write_text("import os,pathlib\n"
                           "pathlib.Path(os.environ['CONSOLE_DATA_DIR'],"
                           "'tasks-live.json').write_text('123')\n")
        TASKS_LIVE_PY = _bad_tk
        _r = cycle(state)
        check("tasks源非对象数字不崩明标不假绿",
              _r["ok"] and _r["tasksGeneratedAt"] is None
              and _r["tasksState"] is None
              and "非对象" in (_r.get("tasksError") or "")
              and "非对象" in (json.loads(HEARTBEAT.read_text())
                               .get("tasksError") or ""))
        TASKS_LIVE_PY = fake_tasks
        # advisory 节流探针 adv_doc0 非对象: 年龄恒 None 触发重产自愈
        (DATA / "advisory-live.json").write_text("[]")
        _r = cycle(state)
        check("advisory节流探针非对象不崩且重产自愈",
              _r["ok"] and _r["advisoryProduceStep"]["ok"]
              and not _r["advisoryProduceStep"].get("skipped")
              and _r["advisoryState"] == "ok"
              and not _r.get("advisoryError"))
        # advisory 生产者产非对象 bool: 终局 adv_doc 明标形状
        (DATA / "advisory-live.json").write_text(json.dumps(
            {"generatedAt": "1970-01-01T00:00:00+00:00"}))
        _bad_adv = td / "nonobj-adv.py"
        _bad_adv.write_text("import sys,pathlib\n"
                            "d=pathlib.Path(sys.argv[sys.argv.index("
                            "'--data-dir')+1])\n"
                            "(d/'advisory-live.json').write_text('true')\n")
        ADVISORY_LIVE_PY = _bad_adv
        _r = cycle(state)
        check("advisory源非对象bool不崩明标不假绿",
              _r["ok"] and _r["advisoryGeneratedAt"] is None
              and _r["advisoryState"] is None
              and "非对象" in (_r.get("advisoryError") or "")
              and "非对象" in (json.loads(HEARTBEAT.read_text())
                               .get("advisoryError") or ""))
        # advisory reasons 非字符串项: 安全拼接不崩 join
        (DATA / "advisory-live.json").write_text(json.dumps(
            {"generatedAt": "1970-01-01T00:00:00+00:00"}))
        _deg_adv = td / "deg-adv.py"
        _deg_adv.write_text(
            "import json,sys,pathlib\n"
            "from datetime import datetime,timezone\n"
            "d=pathlib.Path(sys.argv[sys.argv.index('--data-dir')+1])\n"
            "(d/'advisory-live.json').write_text(json.dumps("
            "{'generatedAt':datetime.now(timezone.utc).isoformat(),"
            "'state':'degraded','reasons':[1,2]}))\n")
        ADVISORY_LIVE_PY = _deg_adv
        _r = cycle(state)
        check("advisory reasons非字符串不崩join",
              _r["ok"] and "1; 2" in (_r.get("advisoryError") or ""))
        ADVISORY_LIVE_PY = fake_adv
        (DATA / "advisory-live.json").write_text(json.dumps(
            {"generatedAt": "1970-01-01T00:00:00+00:00"}))
        cycle(state)  # 恢复 advisory 干净供给, 后续步不受影响
        # supervisor-liveness 生产者产非对象: 不崩明标不假绿
        _bad_sl = td / "nonobj-sl.py"
        _bad_sl.write_text("import sys,pathlib\n"
                           "d=pathlib.Path(sys.argv[sys.argv.index("
                           "'--data-dir')+1])\n"
                           "(d/'supervisor-liveness-live.json').write_text('[]')\n")
        SUPERVISOR_LIVENESS_LIVE_PY = _bad_sl
        _r = cycle(state)
        check("supervisor-liveness源非对象不崩明标不假绿",
              _r["ok"] and _r["supervisorLivenessGeneratedAt"] is None
              and _r["supervisorLivenessState"] is None
              and "非对象" in (_r.get("supervisorLivenessError") or "")
              and "非对象" in (json.loads(HEARTBEAT.read_text())
                               .get("supervisorLivenessError") or ""))
        SUPERVISOR_LIVENESS_LIVE_PY = fake_sl
        cycle(state)  # 恢复监督存活干净供给
        # bot-quota 步失败: 快照照常发布, botQuotaError 明标不连坐
        bad_bq = td / "bad-bot-quota.py"
        bad_bq.write_text("import sys; print('boom', file=sys.stderr); sys.exit(3)\n")
        BOT_QUOTA_PY = bad_bq
        r1c = cycle(state)
        check("bot-quota失败不连坐且明标",
              r1c["ok"] and not r1c["botQuotaStep"]["ok"]
              and "bot_quota 重算失败" in (r1c.get("botQuotaError") or "")
              and json.loads(HEARTBEAT.read_text())["botQuotaError"])
        BOT_QUOTA_PY = fake_bq
        # 水位步失败: 快照照常发布, contextError 明标不连坐
        bad_guard = td / "bad-context-guard.py"
        bad_guard.write_text("import sys; print('boom', file=sys.stderr); sys.exit(3)\n")
        CONTEXT_GUARD = bad_guard
        r1b = cycle(state)
        check("水位失败不连坐且明标", r1b["ok"] and not r1b["contextStep"]["ok"]
              and "水位刷新失败" in (r1b.get("contextError") or "")
              and json.loads(HEARTBEAT.read_text())["contextError"])
        CONTEXT_GUARD = fake_guard
        # core 失败: 不发布, 旧 published 不被冒充新轮, 心跳 stale
        before = sha256(PUBLISHED)
        bad_core = td / "bad-core"
        bad_core.write_text("#!/bin/sh\nexit 3\n"); bad_core.chmod(0o755)
        CORE_BIN = bad_core
        r2 = cycle(state)
        hb = json.loads(HEARTBEAT.read_text())
        check("core 失败轮不 ok 且不发布", not r2["ok"] and sha256(PUBLISHED) == before)
        check("失败心跳 stale+错误留痕", hb["stale"] and hb["consecutiveFailures"] == 1 and hb["lastError"])
        # core 缺失: 明标未构建
        CORE_BIN = td / "nope"
        r3 = cycle(state)
        check("core 缺失明标", not r3["ok"] and "未构建" in r3["error"])
        # 过期快照: core 写旧 generatedAt, 校验拦下
        stale_core = td / "stale-core"
        stale_core.write_text("#!/usr/bin/env python3\nimport json,sys\nfrom pathlib import Path\n"
                              "Path(sys.argv[2],'console-snapshot.json').write_text("
                              "json.dumps({'generatedAt':'1970-01-01T00:00:00+00:00'}))\n")
        stale_core.chmod(0o755)
        CORE_BIN = stale_core
        r4 = cycle(state)
        check("过期快照被校验拦下", not r4["ok"] and "不是新快照" in r4["error"])
        # core 空转 rc=0 不写: generatedAt 不前进判失败
        idle_core = td / "idle-core"
        idle_core.write_text("#!/bin/sh\nexit 0\n"); idle_core.chmod(0o755)
        CORE_BIN = idle_core
        # 先恢复一份新鲜快照作上轮
        import datetime as _dt
        SNAPSHOT.write_text(json.dumps({"generatedAt": _dt.datetime.now(_dt.timezone.utc).isoformat()}))
        r5 = cycle(state)
        check("core 空转不前进判失败", not r5["ok"] and "未比上轮" in r5["error"])
        # 未来时间戳判失败
        future_core = td / "future-core"
        future_core.write_text("#!/usr/bin/env python3\nimport datetime,json,sys\nfrom pathlib import Path\n"
                               "Path(sys.argv[2],'console-snapshot.json').write_text("
                               "json.dumps({'generatedAt':(datetime.datetime.now(datetime.timezone.utc)"
                               "+datetime.timedelta(days=3650)).isoformat()}))\n")
        future_core.chmod(0o755)
        CORE_BIN = future_core
        r6 = cycle(state)
        check("未来时间戳判失败", not r6["ok"] and "不是新快照" in r6["error"])
        # flock 单实例: 已持锁时第二把拿不到
        check("flock 首把拿到", acquire_lock())
        check("flock 第二把被拒(重复 watch 不双写)", not acquire_lock())
    DATA, CORE_BIN, PUBLISH_WEB, PUBLISH_OUT, SNAPSHOT, PUBLISHED, HEARTBEAT, LOCKFILE, PIDFILE, CONTEXT_GUARD, CONTEXT_REFRESH, HEALTH_EXTRA_OUTS, BOT_QUOTA_PY, BOT_QUOTA_REFRESH, SKILL_REGISTRY_REFRESH, SANSHENG_REFRESH, DASHBOARD_REFRESH, REALTIME_SEARCH_REFRESH, TASKS_REFRESH, TASKS_LIVE_PY, ADVISORY_REFRESH, ADVISORY_LIVE_PY, SUPERVISOR_LIVENESS_REFRESH, SUPERVISOR_LIVENESS_LIVE_PY, HEARTBEAT_PROJECTION_PY, HEARTBEAT_PROJECTION_REFRESH, run = saved
    ok = all(c["ok"] for c in checks)
    # 计数守卫: 真子进程须降至约 150 以内且进程内/真烟雾真执行,
    # 超标直接抛错不假绿 (不新增 check, 断言集保持不变)。
    print(f"selftest done cycles={_prog['cycle']} "
          f"real_cycles={_prog['real_cycles']} "
          f"subprocess_real={_prog['real']} inproc={_prog['inproc']} "
          f"by_script={json.dumps(_prog['by_script'], sort_keys=True)} "
          f"inproc_by_script="
          f"{json.dumps(_prog['inproc_by_script'], sort_keys=True)} "
          f"checks={sum(c['ok'] for c in checks)}/{len(checks)} "
          f"elapsed={time.time() - _t0:.1f}s",
          file=sys.stderr, flush=True)
    if _prog["real"] > 150 or _prog["inproc"] == 0 \
            or _prog["real_cycles"] < 2:
        raise AssertionError(
            f"selftest 提速计数守卫失败: real={_prog['real']} "
            f"inproc={_prog['inproc']} real_cycles={_prog['real_cycles']}")
    print(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False, indent=1))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description="常驻快照重产+发布循环")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--watch", type=int, nargs="?", const=DEFAULT_INTERVAL, metavar="SEC")
    ap.add_argument("--start", action="store_true")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--interval", type=int, default=DEFAULT_INTERVAL)
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.stop:
        print(json.dumps(stop(), ensure_ascii=False)); return 0
    if a.status:
        print(json.dumps(status(), ensure_ascii=False, indent=1)); return 0
    if a.start:
        print(json.dumps(start(a.interval), ensure_ascii=False, indent=1)); return 0
    if a.watch is not None:
        if a.watch < 5:
            print(json.dumps({"ok": False, "err": f"--watch 间隔至少 5s, 收到 {a.watch}"}, ensure_ascii=False))
            return 2
        return watch(a.watch)
    if not acquire_lock():
        print(json.dumps({"ok": False, "loop": "already-running", "pid": daemon_pid(),
                          "err": "常驻循环在跑, --once 不双写不写心跳"}, ensure_ascii=False))
        return 1
    state = {"cycles": 0, "failures": 0, "intervalSec": a.interval}
    result = cycle(state)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
