#!/usr/bin/env python3
"""自主进化纠错闭环: 想法登记->验证->奖惩积分->纠错规则升入守则候选->复发扣分.
数据 ledger.jsonl 只追加; score 汇总; promote 生成守则候选条目(总控确认才进 COMMON-RULES)."""
import json,sys,os,datetime
D=os.path.dirname(os.path.abspath(__file__)); L=os.path.join(D,"ledger.jsonl")
def add(kind,who,text,points=0,ref=""):
    e={"ts":datetime.datetime.now().isoformat(timespec="seconds"),"kind":kind,"who":who,"text":text,"points":points,"ref":ref}
    open(L,"a").write(json.dumps(e,ensure_ascii=False)+"\n"); return e
def load(): return [json.loads(x) for x in open(L)] if os.path.exists(L) else []
def score():
    s={}
    for e in load(): s[e["who"]]=s.get(e["who"],0)+e["points"]
    return dict(sorted(s.items(),key=lambda kv:-kv[1]))
if __name__=="__main__":
    c=sys.argv[1]
    if c=="idea": print(add("idea",sys.argv[2],sys.argv[3],1))
    elif c=="verify": print(add("verify",sys.argv[2],sys.argv[3],15 if sys.argv[4]=="pass" else -10,sys.argv[3]))
    elif c=="mistake": print(add("mistake",sys.argv[2],sys.argv[3],-10))
    elif c=="correct": print(add("correct",sys.argv[2],sys.argv[3],20))  # 纠错规则
    elif c=="recur": print(add("recur",sys.argv[2],sys.argv[3],-30))  # 同错复发重扣
    elif c=="score": print(json.dumps(score(),ensure_ascii=False))
    elif c=="promote":  # 纠错条目导出守则候选
        out=[e for e in load() if e["kind"]=="correct"]
        open(os.path.join(D,"rule-candidates.md"),"w").write("\n".join(f"- [{e['ts'][:10]} {e['who']}] {e['text']}" for e in out)+"\n")
        print(len(out))
