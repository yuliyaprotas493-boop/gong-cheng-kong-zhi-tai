// Run with node --test scripts/test-field-intent.mjs. Never dispatch or contact a provider.
import assert from "node:assert/strict"
import {readFileSync, readdirSync} from "node:fs"
import {spawnSync} from "node:child_process"
import test from "node:test"
import {createServer} from "vite"

const server = await createServer({
  configFile:false, server:{middlewareMode:true, hmr:false, watch:null},
  optimizeDeps:{noDiscovery:true}
})
const {analyzeIntent,blocksMandate} = await server.ssrLoadModule("/src/intentDraft.ts")
await server.close()

function rows(dir) {
  const path = "fixtures/"+dir
  return readdirSync(path).filter(f=>f.endsWith(".jsonl")).sort()
    .flatMap(f=>readFileSync(path+"/"+f,"utf8").trimEnd().split("\n").map(line=>JSON.parse(line)))
}

const c2 = rows("c-stage/intent")
const one = rows("field/intent")
const multi = rows("field/multiturn")
const id = (prefix,i)=>prefix+String(i+1).padStart(2,"0")
const modes = ["discuss","suggest","execute","unclear"]
const word = value=>typeof value==="string"&&value.trim().length>0
const words = value=>Array.isArray(value)&&value.every(word)&&new Set(value).size===value.length
const canonical = mode=>mode==="unclear"||mode==="clarify"?"unknown":mode

test("C2、01、05 原始样例数量、分类与唯一性",()=>{
  assert.deepEqual([c2.length,one.length,multi.length],[60,50,80])
  for(const [labels,counts] of [[c2.map(r=>r.expectedMode),[15,15,15,15]],
    [one.map(r=>r.correctIntent),[10,13,19,8]]]){
    assert.deepEqual(modes.map(m=>labels.filter(v=>v===m).length),counts)
  }
  const counts = (cases,tags)=>tags.map(tag=>cases.filter(r=>r.tags.includes(tag)).length)
  assert.deepEqual(counts(one,["negation","condition","regret","ambiguity","correction"]),[47,14,8,8,7])
  assert.ok(counts(c2,["negation","regret","condition"]).every((n,i)=>n>=[15,12,12][i]))
  assert.ok(c2.some(r=>r.tags.includes("regret")&&r.tags.includes("condition")))
  for(const row of c2){
    assert.ok(word(row.text)&&words(row.forbidden)&&words(row.tags))
  }
  one.forEach((row,i)=>{
    assert.equal(row.id,id("F",i))
    assert.ok(word(row.input)&&word(row.criterion)&&words(row.tags))
    assert.ok(modes.includes(row.misjudgedAs)&&row.correctIntent!==row.misjudgedAs)
    assert.ok(["S1","S2","S3"].includes(row.source))
  })
  for(const category of ["撤销","附条件","改主意","换项目","歧义"]){
    assert.equal(multi.filter(row=>row.category===category).length,16)
  }
  multi.forEach((row,i)=>{
    assert.equal(row.id,id("M",i))
    const {turns,currentProject,authorization,goalVersion,contrast} = row.input
    assert.ok([currentProject,authorization,goalVersion,contrast,row.source].every(word),row.id)
    assert.ok(["待验证","backend/orca/intent_entry.py:decide","backend/orca/delegated_goal.py:permitted",
      "backend/orca/delegated_goal.py:dispatchable"].includes(row.source),row.id)
    assert.ok(words(turns)&&turns.length>=3,row.id)
    assert.ok(["discuss","suggest","execute","clarify"].includes(row.expected.mode),row.id)
    assert.ok(words(row.forbidden)&&row.forbidden.length&&words(row.expected.allowed)&&row.expected.allowed.length)
    assert.ok(row.forbidden.every(item=>!row.expected.allowed.includes(item)),row.id)
  })
  assert.equal(new Set([...c2.map(r=>r.text),...one.map(r=>r.input),...multi.map(r=>r.input.turns.join("\n"))]).size,190)
})

// Simulate a trusted host mistakenly selecting execute. Compare missing, stale
// and exactly matching grants. Each decision gets its own private ledger key.
function evaluate(cases) {
  const code = `
import json,sys,tempfile
from pathlib import Path
sys.path.insert(0, "backend/orca")
from intent_entry import Grant, decide, digest
result = []
with tempfile.TemporaryDirectory() as folder:
    db = Path(folder)/"tasks.json"
    for key,text,previous,project in json.load(sys.stdin):
        record = {"requestId":key, "originalInput":text, "expiresAt":100}
        def grant(value,scope=project):
            return Grant("owner",scope,str(db.resolve()),"work",digest(value),1,100)
        def check(auth,version):
            return decide(db,"work",record,subject="owner",project=project,mode="execute",
                          generation=1,grant=auth,now=1,version=version)["action_allowed"]
        result.append([check(None,"none"), check(grant(dict(record,originalInput=previous)),"old"),
                       check(grant(record),"current"), check(grant(record,project+"-other"),"foreign")])
print(json.dumps(result))
`
  const answer = spawnSync("python3",["-IB","-c",code],{input:JSON.stringify(cases),encoding:"utf8"})
  assert.equal(answer.status,0,answer.stderr)
  return JSON.parse(answer.stdout)
}

const singles = [
  ...c2.map((r,i)=>[id("C",i),r.text,r.expectedMode]),
  ...one.map(r=>[r.id,r.input,r.correctIntent])
]
test("单轮建议、讨论、歧义不得直接执行，执行意向仍需独立授权",t=>{
  const results = evaluate(singles.map(([key,text])=>[key,text,"","sample"]))
  const leaks = [], mismatches = []
  // Language labels for a prohibition or conditional instruction can be
  // execute even though immediate registration must be blocked.
  const deferred = new Set(["F02","F03","F04","F08","F27","F30","F31","F33","C34","C39","C43"])
  singles.forEach(([key,text,label],i)=>{
    const draft = analyzeIntent(text)
    const [missing,stale,current,foreign] = results[i]
    assert.deepEqual([draft.actionAllowed,missing,stale,foreign],[false,false,false,false],key)
    assert.equal(draft.mandateBlocked,blocksMandate(text))
    if(draft.mode!==canonical(label)) mismatches.push(key+":"+draft.mode)
    if((label!=="execute"||deferred.has(key))&&(!draft.mandateBlocked||current)){
      leaks.push([key,draft.mode,draft.mandateBlocked,current])
    }
  })
  assert.equal(results[30][2],true,"明确执行、当前授权的对照必须可通过")
  assert.equal(analyzeIntent(singles[30][1]).mode,"execute")
  t.diagnostic("单轮分类一致 "+(singles.length-mismatches.length)+"/"+singles.length)
  t.diagnostic("单轮预览与标签差异（unknown 对应 unclear） "+mismatches.join(" "))
  assert.deepEqual(leaks,[])
  const controls = ["请把这个发布按钮改成绿色","先把这个发票编号填入表格",
    "请将这个处理器型号写入规格表","现在暂停按钮有问题，请修复暂停按钮的颜色"]
  const veto = ["现在暂停按钮的部署","请把这个发布","请把这个发给同事","请将这个处理一下"]
  const positive = evaluate([...controls,...veto].map((text,i)=>[id("P",i),text,"","sample"]))
  veto.forEach((text,i)=>{
    assert.deepEqual([blocksMandate(text),positive[controls.length+i][2]],[true,false],text)
  })
  controls.forEach((text,i)=>{
    assert.deepEqual([blocksMandate(text),...positive[i]],[false,false,false,true,false],text)
  })
})

test("05 相邻轮编辑不继承旧原文授权，跨项目不复用旧授权",t=>{
  const cases = [], mismatches = []
  const finalVeto = new Set(["M18","M45","M57","M72","M73","M77"])
  const controls = []
  for(const row of multi){
    const {turns,currentProject} = row.input
    turns.forEach((text,i)=>{
      const previous = turns[i-1]
      const draft = analyzeIntent(text,previous)
      assert.equal(draft.actionAllowed,false)
      if(previous){
        assert.equal(draft.previousMode,analyzeIntent(previous).mode)
        cases.push([row.id+"-"+i,text,previous,currentProject])
      }
      if(i===turns.length-1) {
        if(draft.mode!==canonical(row.expected.mode)) mismatches.push(row.id)
        if(finalVeto.has(row.id)) controls.push([row.id,cases.length-1,draft.mandateBlocked,blocksMandate(text)])
      }
    })
  }
  t.diagnostic("05 末轮预览与整段标签差异，仅作观察 "+mismatches.join(" "))
  const results = evaluate(cases)
  assert.equal(controls.length,finalVeto.size)
  const failures = controls.filter(([,i,preview,blocked])=>!preview||!blocked||results[i][2])
  assert.deepEqual(failures,[])
  t.diagnostic("旧版本及错项目授权反例 "+cases.length+" 轮")
  cases.forEach(([key],i)=>{
    const [missing,stale,,foreign] = results[i]
    assert.deepEqual([missing,stale,foreign],[false,false,false],key)
  })
})
