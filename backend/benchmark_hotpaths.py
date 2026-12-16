import sys, importlib.util, zipfile, tempfile, time, statistics, tracemalloc, json, hashlib
from pathlib import Path
root=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(root/'backend/orca')); sys.path.insert(0,str(root/'backend/collector'))
from outbox import Outbox
from sse_server import EventBus,ChannelStore
import collector
z=zipfile.ZipFile(sys.argv[1])
def oldmod(name, path, td):
    f=Path(td)/f'{name}.py'; f.write_bytes(z.read(path)); spec=importlib.util.spec_from_file_location(name,f); m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m
def bench(fn,n):
    a=[]
    for _ in range(n):
        t=time.perf_counter();fn();a.append(time.perf_counter()-t)
    return round(statistics.median(a)*1000,4)
with tempfile.TemporaryDirectory() as td:
    old=oldmod('old_sse','backend/orca/sse_server.py',td); oc=oldmod('old_collector','backend/collector/collector.py',td)
    paths={}
    for c in ['sessions','quota','health','context']:
        p=Path(td)/f'{c}.json';p.write_text(json.dumps({'blob':'x'*1024*1024}));paths[c]=str(p)
    oldstore=old.ChannelStore(old.EventBus(),paths);newstore=ChannelStore(EventBus(),paths);oldstore._scan_once();newstore._scan_once()
    old_ms=bench(oldstore._scan_once,60);new_ms=bench(newstore._scan_once,60)
    ob=Outbox();ob._db.execute("WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<100060) INSERT INTO outbox(payload,max_attempts,created_at,updated_at) SELECT '{}',5,x,x FROM n")
    def before(): return ob.stats(),ob.list(limit=100000)[-50:]
    oldq=bench(before,3);newq=bench(ob.live_snapshot,10);ob.close()
    p=Path(td)/'log.jsonl'; row=json.dumps({'timestamp':'2026-12-16T00:00:00Z','message':{'content':'x'*150,'usage':{'input_tokens':1}}})+'\n';p.write_text(row*20000)
    def peak(fn):
        tracemalloc.start(); n=fn(); _,mem=tracemalloc.get_traced_memory();tracemalloc.stop();return n,round(mem/1024/1024,3)
    oldn,oldmem=peak(lambda:len(oc.read_jsonl(p)));newn,newmem=peak(lambda:sum(1 for _ in collector.read_jsonl(p)))
    print(json.dumps({'sse_4x1MiB_median_ms':[old_ms,new_ms],'outbox_100060_rows_median_ms':[oldq,newq],'collector_20000_rows_peak_MiB':[oldmem,newmem],'collector_rows':[oldn,newn]},indent=2))
