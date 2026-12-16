#!/usr/bin/env python3
"""免费模型并行派活调度器 — 供工程控制台调度层调用。
机制(2026-12-14 实测+官方文档):
- 免费清单动态拉 https://opencode.ai/zen/v1/models 筛 -free,排除 EXCLUDE 里的模型,不写死
- 只能走 opencode run 客户端(直连API被门控拒);二进制 ~/.opencode/bin/opencode
- 同IP共享每日桶(OWN_BUCKET 里的模型独立桶);全局并发信号量默认3,启动错峰500ms
- 429/FreeUsageLimitError: 解析 retry-after 停车该桶到重置(预期UTC午夜=北京08:00),任务切其他桶,不重试风暴
- 数据分级: 代码活只派零保留 deepseek-v4.1-flash-free/hy4-flash-free/mimo; 隐身/NVIDIA只派无敏感杂活
- 台账 ledger.jsonl + status.json 供控制台读: 通道/桶状态/当日用量/撞限记录,逐日学实际限额
用法: dispatch.py run tasks.json   # [{"id","prompt","sensitive":bool}]
      dispatch.py status            # 输出控制台用 JSON
"""
import json, subprocess, sys, time, urllib.request, pathlib, concurrent.futures, datetime
HERE = pathlib.Path(__file__).parent
BIN = str(pathlib.Path.home() / ".opencode/bin/opencode")
ZERO_RETENTION = {"deepseek-v4.1-flash-free","hy4-flash-free","mimo-v2.6-flash-free"}
import os as _os
OWN_BUCKET = set(filter(None, _os.environ.get("DISPATCH_OWN_BUCKET", "").split(",")))
EXCLUDE = set(filter(None, _os.environ.get("DISPATCH_EXCLUDE", "").split(",")))
MAX_CONC, STAGGER = 3, 0.5

def free_models():
    out=subprocess.run(["curl","-s","-m","20","https://opencode.ai/zen/v1/models"],capture_output=True,text=True).stdout
    ids=[m["id"] for m in json.loads(out)["data"]]
    return [i for i in ids if i.endswith("-free") and i not in EXCLUDE]

def bucket(m): return m if m in OWN_BUCKET else "shared"
def load_state():
    p = HERE/"state.json"
    return json.loads(p.read_text()) if p.exists() else {"parked":{},"usage":{}}
def save_state(s): (HERE/"state.json").write_text(json.dumps(s,ensure_ascii=False,indent=1))

def pick(models, state, sensitive):
    now = time.time()
    pool = [m for m in models if state["parked"].get(bucket(m),0) < now]
    if sensitive: pool = [m for m in pool if m in ZERO_RETENTION]  # fail closed, never fallback to unverified retention
    # 独立桶优先分流,其次当日用量少
    pool.sort(key=lambda m:(0 if m in OWN_BUCKET else 1, state["usage"].get(bucket(m),0)))
    return pool[0] if pool else None

def run_one(task, model):
    t0=time.time()
    try:
        p = subprocess.run([BIN,"run","-m",f"opencode/{model}",task["prompt"]],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
        out = (p.stdout+p.stderr)[-4000:]
        limited = "429" in out or "FreeUsageLimit" in out or "FreeTierError" in out
        return {"id":task["id"],"model":model,"bucket":bucket(model),"ok":p.returncode==0 and not limited,
                "limited":limited,"secs":round(time.time()-t0,1),"tail":out[-800:]}
    except Exception as e:
        return {"id":task["id"],"model":model,"bucket":bucket(model),"ok":False,"limited":False,
                "secs":round(time.time()-t0,1),"tail":str(e)[:300]}

def main():
    if sys.argv[1:2]==["status"]:
        s=load_state(); print(json.dumps({"free_models":free_models(),"max_conc":MAX_CONC,
            "parked":s["parked"],"usage_today":s["usage"],
            "channels_file":"channels.json"},ensure_ascii=False,indent=1)); return
    tasks=json.loads(pathlib.Path(sys.argv[2]).read_text()); models=free_models(); s=load_state()
    today=datetime.date.today().isoformat()
    if s.get("day")!=today: s={"day":today,"parked":{},"usage":{}}
    results=[]
    with concurrent.futures.ThreadPoolExecutor(MAX_CONC) as ex:
        futs=[]
        for t in tasks:
            m=pick(models,s,t.get("sensitive",False))
            if not m: results.append({"id":t["id"],"ok":False,"tail":"全部免费桶停车,切订阅通道"}); continue
            s["usage"][bucket(m)]=s["usage"].get(bucket(m),0)+1
            futs.append(ex.submit(run_one,t,m)); time.sleep(STAGGER)
        for f in futs:
            r=f.result(); results.append(r)
            if r["limited"]:  # 停车到UTC午夜
                reset=datetime.datetime.now(datetime.timezone.utc).replace(hour=0,minute=0,second=0)+datetime.timedelta(days=1)
                s["parked"][r["bucket"]]=reset.timestamp()
    save_state(s)
    with open(HERE/"ledger.jsonl","a") as fh:
        for r in results: fh.write(json.dumps({**r,"at":datetime.datetime.now().isoformat()},ensure_ascii=False)+"\n")
    (HERE/"status.json").write_text(json.dumps({"at":datetime.datetime.now().isoformat(),
        "free_models":models,"results":results,"usage_today":s["usage"],"parked":s["parked"]},ensure_ascii=False,indent=1))
    print(json.dumps(results,ensure_ascii=False,indent=1))

if __name__=="__main__": main()
