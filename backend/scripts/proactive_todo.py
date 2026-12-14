#!/usr/bin/env python3
"""主动待办发现：从长期记忆/现行快照/共同守则扫描未完成事项，生成控制台可消费 JSON。
借 mem0/hindsight 的记忆分层思想（事实层/现行层/规则层分开扫），不引入外部服务。
提醒分级：urgent=钱/安全/卡住，decision=待用户定，todo=未完成。去重按归一化文本。"""
import json, re, sys
from pathlib import Path
HOME=Path.home()
SOURCES=[("memory",HOME/"MEMORY.md"),("current",HOME/"workspace/goals/example-project/work/agents/shared/CURRENT.md"),("rules",HOME/"workspace/goals/example-project/work/agents/shared/COMMON-RULES.md")]
KEYS={"urgent":r"超线|余额|限额|卡住|失效|被拒|429|安全|泄露","decision":r"待用户|待定|待裁决|等她|需确认|未验收|待真机","todo":r"未做|未通|未接|待办|残余|缺口|还没|未完成|待补"}
def scan():
    items={}; 
    for layer,path in SOURCES:
        if not path.exists(): continue
        for line in path.read_text(errors="ignore").splitlines():
            s=line.strip(" -#")
            if len(s)<12 or len(s)>220: continue
            if re.search(r"已停用|已作废|已落地|已完成|定案|永久约束|以后干活",s): continue
            for level,pat in KEYS.items():
                if re.search(pat,s):
                    key=re.sub(r"\W","",s)[:60]
                    if key not in items: items[key]={"level":level,"layer":layer,"text":s}
                    break
    order={"urgent":0,"decision":1,"todo":2}
    return sorted(items.values(),key=lambda x:order[x["level"]])
if __name__=="__main__":
    items=scan()
    out={"generated":"2026-12-14","count":len(items),"by_level":{l:sum(1 for i in items if i["level"]==l) for l in KEYS},"items":items[:60],
         "reminder_policy":"urgent立刻报；decision攒一条进待我定；todo进控制台不打扰聊天"}
    dest=Path(__file__).parent/"proactive-todos.json"; dest.write_text(json.dumps(out,ensure_ascii=False,indent=1))
    print(json.dumps({k:out[k] for k in ("count","by_level")},ensure_ascii=False))
    for i in items[:8]: print(i["level"],i["text"][:90])
    assert items and out["by_level"]["decision"]>=0
    print("PASS proactive scan, json written",dest)
