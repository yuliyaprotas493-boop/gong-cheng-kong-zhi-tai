import assert from "node:assert/strict"
import test from "node:test"
import {createElement} from "react"
import {renderToStaticMarkup} from "react-dom/server"
import {createServer} from "vite"

const server = await createServer({
  configFile:false, server:{middlewareMode:true,hmr:false,watch:null},
  optimizeDeps:{noDiscovery:true},
})
const {analyzeIntent,blocksMandate} = await server.ssrLoadModule("/src/intentDraft.ts")
const {IntentPreview} = await server.ssrLoadModule("/src/ui/IntentPreview.tsx")
await server.close()

test("区分讨论、方案、执行意向与不确定输入，不签发权限",()=>{
  for (const [text,mode] of [
    ["","unknown"],["这个嘛","unknown"],["先讨论一下","discuss"],["能不能改一下首页？","discuss"],
    ["要不要上线？","discuss"],["如果直接执行会怎样？","discuss"],["给我两个方案，先别做","suggest"],
    ["先给建议，怎么改首页？","suggest"],["请帮我修改登录页","execute"],["直接执行，别动后端","execute"],
    ["别执行，直接做","unknown"],["不要执行","unknown"],["不要上线，直接上线","unknown"],["改首页，不对外发布","execute"],["先给方案再执行","suggest"],
  ]) {
    const draft = analyzeIntent(text)
    assert.equal(draft.mode,mode,text)
    assert.equal(draft.actionAllowed,false)
  }
})

test("硬要求、边界、涉及范围和原话分开，禁止发布不算发布请求",()=>{
  const draft=analyzeIntent("帮我改首页，必须适配手机，别动后端，不要上线")
  assert.equal(draft.goal,"帮我改首页")
  assert.deepEqual(draft.requirements,["必须适配手机"])
  assert.deepEqual(draft.boundaries,["别动后端","不要上线"])
  assert.deepEqual(draft.impact,["界面"])
})

test("撤回与后续纠正覆盖原动作",()=>{
  for (const text of ["帮我改首页，先别改首页","帮我改首页，不做了","帮我改首页，算了","帮我改首页，先别执行"]) {
    const draft = analyzeIntent(text)
    assert.equal(draft.mode,"unknown",text)
    assert.deepEqual(draft.retracted,["帮我改首页"])
    assert.equal(draft.goal,"")
  }
  const revised=analyzeIntent("立即发布，算了，先讨论登录页")
  assert.equal(revised.mode,"discuss")
  assert.equal(revised.goal,"先讨论登录页")
  assert.deepEqual(revised.impact,["界面"])
})

test("版本比较按原文分句，不继承旧执行意向",()=>{
  const base = "修改首页，不要上线"
  assert.equal(analyzeIntent(base,base).change,"same")
  const extra=analyzeIntent(base+"。补充：必须支持手机",base)
  assert.equal(extra.change,"supplement")
  assert.deepEqual(extra.added,["补充：必须支持手机"])
  const revised=analyzeIntent("只给方案，不要上线",base)
  assert.equal(revised.mode,"suggest")
  assert.equal(revised.previousMode,"execute")
  assert.deepEqual(revised.removed,["修改首页"])
  assert.equal(revised.change,"revision")
  assert.equal(analyzeIntent("",base).mode,"unknown")
})

test("渲染真实组件，原文转义，按钮不提交表单",()=>{
  const html = text=>renderToStaticMarkup(createElement(IntentPreview,{text}))
  assert.equal(html(" "),"")
  const result = html("修改首页<script>alert(1)</script>，必须兼容手机，不要上线")
  assert.match(result,/本地预览 · 执行意向/)
  assert.match(result,/不会执行任务或更改现有授权/)
  assert.match(result,/type="button"/)
  assert.match(result,/&lt;script&gt;/)
  assert.doesNotMatch(result,/<script>/)
})

test("撤销、讨论、建议与明确停止要求拦截登记，普通未知和局部边界不升级",()=>{
  for (const text of [
    "帮我改首页，取消改首页","先执行，不，还是不要了","马上执行，撤回","帮我改首页，先不改首页了",
    "帮我做个网站，算了先聊聊","先别执行","禁止直接执行任务","先别动手","只给建议不要执行",
    "帮我比较两种排班方案，优先周末，先不要发布。","不要派发任务","先别做任何操作",
    "不授权执行","只讨论","给我一个方案","请先 别 执行","能不能执行？","直接改，先停一下",
    "不要上线，直接上线","帮我做网站，改为做海报",
  ]) {
    assert.equal(blocksMandate(text),true,text)
    assert.equal(analyzeIntent(text).mandateBlocked,true,text)
    assert.equal(analyzeIntent(text).actionAllowed,false,text)
  }
  for (const text of ["原始目标","这个嘛","修改首页，不要上线","别动后端，改首页","请直接开发","写一个识别执行状态的程序"]) {
    assert.equal(blocksMandate(text),false,text)
    assert.equal(analyzeIntent(text).actionAllowed,false,text)
  }
  assert.equal(analyzeIntent("帮我做个网站，算了先聊聊").mode,"discuss")
  assert.equal(analyzeIntent("帮我比较两种排班方案，优先周末，先不要发布。").mode,"suggest")
  assert.equal(analyzeIntent("帮我改首页，取消改首页").goal,"")
  assert.match(renderToStaticMarkup(createElement(IntentPreview,{text:"先不执行"})),/不能直接登记执行/)
})

test("禁止操作、产品名称和有条件暂停分别处理",()=>{
  for (const text of ["请勿执行","请 勿 执行","开发首页，请勿动手","不要发布","禁止上线","请勿推荐系统，先给建议"]) {
    assert.equal(blocksMandate(text),true,text)
  }
  for (const text of ["给我做一个产品推荐系统","请帮我开发一个建议反馈页面","修复登录页，如果预算不够先停下"]) {
    assert.equal(analyzeIntent(text).mode,"execute",text)
    assert.equal(blocksMandate(text),false,text)
  }
  assert.equal(blocksMandate("帮我改首页但不要上线"),false)
  assert.equal(blocksMandate("改首页不要发布"),false)
  assert.equal(blocksMandate("改首页但是不要改首页"),true)
  assert.deepEqual(analyzeIntent("修复登录页，如果预算不够先停下").boundaries,["如果预算不够先停下"])
  for (const text of ["推荐系统怎么做？","给我推荐系统","开发推荐系统，先给建议","修复登录页，如果不行就先不要执行"]) {
    assert.equal(blocksMandate(text),true,text)
  }
})

test("时间、成本、优先顺序、建议和禁止按原文展示，撤回项不算现行要求",()=>{
  const draft=analyzeIntent("给我两个方案，周末前完成，预算50元，优先手机，不要发布")
  assert.deepEqual(draft.suggestions,["给我两个方案"])
  assert.deepEqual(draft.timing,["周末前完成"])
  assert.deepEqual(draft.cost,["预算50元"])
  assert.deepEqual(draft.priority,["优先手机"])
  assert.deepEqual(draft.prohibitions,["不要发布"])
  assert.deepEqual(analyzeIntent("明天修改首页，算了，先聊聊").timing,[])
  for(const text of ["修改首页，未经确认不要真的执行","修复登录页，先只做分析","请仅进行分析"]) {
    assert.equal(blocksMandate(text),true,text)
  }
  assert.match(renderToStaticMarkup(createElement(IntentPreview,{text:"这个嘛"})),/待澄清/)
})

test("确认以后、并列否定及指代撤销不能登记，检查命令仍需授权",()=>{
  for(const text of ["等我确认以后再执行","先别发布，也别改首页","帮我改首页，先别做这件事",
    "请检查登录按钮是否有效？","请检查是否执行","等我批准之后再改"]) {
    assert.equal(blocksMandate(text),true,text)
  }
  const check="请检查登录按钮是否有效"
  assert.equal(blocksMandate(check),false)
  assert.equal(analyzeIntent(check).mode,"execute")
  assert.equal(analyzeIntent(check).actionAllowed,false)
})

test("等待授权、批准条件和指代暂停均阻断执行意向",()=>{
  for(const text of [
    "帮我检查登录功能是否正常，等我通知再做",
    "等我说可以后再执行",
    "只在我确认后执行",
    "请改首页，等我审批以后再执行",
    "帮我改首页，待批准后执行",
    "帮我改首页，先别做这个",
    "帮我改首页，等我确认完再执行",
  ]) assert.equal(blocksMandate(text),true,text)
})

test("待审批时解释阻断原因，不混同意图不明或明确撤销",()=>{
  const html = text=>renderToStaticMarkup(createElement(IntentPreview,{text}))
  for (const text of ["请改首页，等我审批以后再执行","待批准后执行","等我确认完再执行"]) {
    assert.match(html(text),/先确认或审批，不能直接登记执行/)
    assert.doesNotMatch(html(text),/待澄清|意图不明|包含讨论/)
  }
  assert.doesNotMatch(html("先别执行"),/先确认或审批/)
})
