#!/usr/bin/env python3
"""免费池工具库测试（隔离库，未接生产）。原批次关键例 + safe_text。"""
import math, sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from freepool_utils import (clamp_percent, fmt_dur, pct_text, fmt_bytes,
                            clamp_int, truncate_text, mask_middle, safe_text)
fails=[]; count=0
def check(name,got,exp):
    global count; count+=1
    if got!=exp: fails.append(f"{name}: got={got!r} exp={exp!r}")
# clamp_percent (池1)
for a,e in [(55,55),("55%",55),(" 55.9 ",55),(150,100),(-3,0),(None,None),(True,None),("x",None),("",None),(float("nan"),None),(float("inf"),None),([],None)]:
    check(f"clamp_percent{a!r}",clamp_percent(a),e)
# fmt_dur (池2)
for a,e in [(0,"0s"),(59,"59s"),(60,"1m00s"),(3661,"1h01m01s"),(59.9,"59s"),(-1,"未知"),(True,"未知"),("60","未知"),(float("inf"),"未知"),(Decimal("90"),"1m30s"),(Fraction(3,2),"1s"),(Decimal("NaN"),"未知")]:
    check(f"fmt_dur{a!r}",fmt_dur(a),e)
# pct_text (池3)
for a,e in [(0,"0%"),(33.5,"34%"),(33.4,"33%"),(150,"100%"),(-5,"0%"),(None,"未知"),(True,"未知"),("50","未知"),(float("nan"),"未知")]:
    check(f"pct_text{a!r}",pct_text(a),e)
# fmt_bytes (池4A)
for a,e in [(0,"0B"),(512,"512B"),(1024,"1.0KB"),(1536,"1.5KB"),(1024**2,"1.0MB"),(-1,"未知"),(None,"未知"),(True,"未知"),(float("inf"),"未知"),(1023.6,"1.0KB")]:
    check(f"fmt_bytes{a!r}",fmt_bytes(a),e)
# clamp_int (池4B)
for args,e in [((5,0,10),5),((-1,0,10),0),((99,0,10),10),((5.9,0,10),5),((None,0,10),None),((True,0,10),None),((5,10,0),None),((5,True,10),None),((float("nan"),0,10),None)]:
    check(f"clamp_int{args}",clamp_int(*args),e)
# truncate_text (池5A)
for args,e in [(("abc",5),"abc"),(("abcdef",4),"abc…"),(("abcdef",1),"…"),((123,3),""),(("abc",0),""),(("abc",True),""),(("abc",2.0),"")]:
    check(f"truncate{args}",truncate_text(*args),e)
# mask_middle (池5B)
for args,e in [(("abcdef",),"ab***ef"),(("abcd",2),"***"),(("",2),""),((None,2),""),(("abcdef",0),"***"),(("abcdef",True),"***"),(("你好世界朋友",2),"你好***朋友")]:
    check(f"mask{args}",mask_middle(*args),e)
# safe_text (池6路B新增)
for args,e in [(("abc",),"abc"),(("",),""),((None,),"") ,((None,"x"),"x"),((True,"x"),"x"),((b"a","x"),"x"),((123,"x"),"x"),(([],"x"),"x"),((None,None),""),((None,123),""),(("a",None),"a")]:
    check(f"safe_text{args}",safe_text(*args),e)
if fails:
    print(f"FAIL {len(fails)}/{count}"); [print(" ",f) for f in fails]; sys.exit(1)
print(f"PASS {count}/{count} (七函数关键例+safe_text)")
