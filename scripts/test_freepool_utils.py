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
# 免费池14 边界特征化（超大有限数展示串无上限为现行语义，锁长度防悄变；超大 int 抛错漏探见下方返工回归）
for a,e in [("1e999",None),("inf%",None),("nan",None),("1_0",10),(10**100,100),(Decimal(55),None),(-0.9,0),("55%%",None),(" % ",None),(float("-inf"),None)]:
    check(f"clamp_percent14{a!r}",clamp_percent(a),e)
for a,e in [(None,"未知"),(float("nan"),"未知"),(float("-inf"),"未知"),(Decimal("Infinity"),"未知"),(Decimal("sNaN"),"未知"),(Fraction(-1,2),"未知"),(Decimal("-0"),"0s"),(0.999,"0s")]:
    check(f"fmt_dur14{a!r}",fmt_dur(a),e)
check("fmt_dur14_huge_len",len(fmt_dur(1e308)),312)
for a,e in [(10**100,"100%"),(-(10**100),"0%"),(Decimal(50),"未知"),(float("-inf"),"未知"),(99.5,"100%"),(0.5,"1%")]:
    check(f"pct_text14{a!r}",pct_text(a),e)
for a,e in [(Decimal(1024),"未知"),("1024","未知"),(float("nan"),"未知"),(float("-inf"),"未知"),(1048575.9,"1.0MB"),(1023.95,"1.0KB"),(0.4,"0B"),(0.5,"1B"),(1024**4,"1.0TB")]:
    check(f"fmt_bytes14{a!r}",fmt_bytes(a),e)
check("fmt_bytes14_huge_len",len(fmt_bytes(1e308)),300)
for args,e in [((10**100,0,10),10),((-0.9,-10,10),0),((Decimal(5),0,10),None),((5,0.0,10),None),((float("inf"),0,10),None),(("5",0,10),None),((5,0,10.0),None)]:
    check(f"clamp_int14{args}",clamp_int(*args),e)
for args,e in [(("abcdef",10**100),"abcdef"),(("",3),""),(("abcdef",-1),""),((None,3),""),((b"abc",2),"")]:
    check(f"truncate14{args}",truncate_text(*args),e)
for args,e in [(("abcdef",10**100),"***"),(("abcdef",-1),"***"),((123,2),""),(("abcdef",2.0),"***"),(("abcdefg",3),"abc***efg")]:
    check(f"mask14{args}",mask_middle(*args),e)
for args,e in [((None,b"x"),""),((0,"x"),"x"),((False,"x"),"x")]:
    check(f"safe_text14{args}",safe_text(*args),e)
# 免费池14返工回归（刑部conditional条件2）：超大输入格式化撞 int→str 4300位上限，
# 原抛 ValueError，现统一回「未知」哨兵不抛错
check("fmt_dur14r_huge_int",fmt_dur(10**5000),"未知")
check("fmt_bytes14r_huge_int",fmt_bytes(10**5000),"未知")
check("fmt_dur14r_huge_decimal",fmt_dur(Decimal("1e5000")),"未知")
if fails:
    print(f"FAIL {len(fails)}/{count}"); [print(" ",f) for f in fails]; sys.exit(1)
print(f"PASS {count}/{count} (七函数关键例+safe_text)")
