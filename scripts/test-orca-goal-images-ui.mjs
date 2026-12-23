import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const types=await readFile(new URL("../src/goalControlTypes.ts",import.meta.url),"utf8")
const ui=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")

test("图片入口仅由服务端 imagesEnabled 显式开启，并要求用户 opt-in",()=>{
  assert.match(types,/imagesEnabled\?:boolean/)
  assert.match(ui,/intake\.imagesEnabled===true&&<section aria-label="目标图片输入">/)
  assert.match(ui,/明确选择将图片用于本目标后续步骤/)
  assert.match(ui,/if\(imageFiles\.length\)\{if\(!imageOptIn\)throw Error/)
  assert.match(ui,/if\(!imageOptIn\)throw Error\("请先明确选择图片用途。"\)/)
})

test("图片只通过 Bearer + MIME 原始 File body 发送到固定上传 route，不使用 base64",()=>{
  assert.match(ui,/fetch\("\/api\/goal-image",\{method:"POST"/)
  assert.match(ui,/Authorization:"Bearer "\+key\.current,"Content-Type":file\.type/)
  assert.match(ui,/body:file\}\)/)
  assert.match(ui,/const signature=new Uint8Array\(await file\.slice\(0,8\)\.arrayBuffer\(\)\)/)
  assert.match(ui,/attachment\.mimeType!==file\.type\|\|attachment\.bytes!==file\.size/)
  assert.doesNotMatch(ui,/goal-image[\s\S]{0,500}base64/)
})

test("仅接受 PNG/JPEG，拒绝空文件，最多 4 张且单张 4 MiB、合计 8 MiB",()=>{
  assert.match(ui,/const goalImageAccept="image\/png,image\/jpeg,\.png,\.jpg,\.jpeg"/)
  assert.match(ui,/MAX_GOAL_IMAGE=4\*1024\*1024,MAX_GOAL_IMAGES=4,MAX_GOAL_IMAGE_TOTAL=8\*1024\*1024/)
  assert.match(ui,/if\(!file\.size\)throw Error\("图片文件不能为空。"\)/)
  assert.match(ui,/if\(file\.size>MAX_GOAL_IMAGE\)/)
  assert.match(ui,/if\(file\.type!=="image\/png"&&file\.type!=="image\/jpeg"\)/)
  assert.match(ui,/if\(next\.reduce\(\(sum,item\)=>sum\+item\.size,0\)\+file\.size>MAX_GOAL_IMAGE_TOTAL\)/)
  assert.match(ui,/setPlan\(undefined\);packet\.current=""/)
  assert.match(ui,/setImageFiles\(next\);imageIds\.current=\[\]/)
  assert.match(ui,/function removeGoalImage\(index:number\).*setPlan\(undefined\)/)
})

test("plan 前逐张上传并将固定 IDs 放入 plan 与 activate 共用的 packet",()=>{
  assert.match(ui,/images=\[\.\.\.imageIds\.current\.slice\(0,imageFiles\.length\)\]/)
  assert.match(ui,/for\(let i=images\.length;i<imageFiles\.length;i\+\+\)\{images\.push\(await uploadGoalImage\(imageFiles\[i\]\)\);imageIds\.current=\[\.\.\.images\]\}/)
  assert.match(ui,/if\(images\.length\|\|intake\.slots\)\{[\s\S]*kind:"orca\.mobile-intake",version:1,originalInput:original/)
  assert.match(ui,/if\(images\.length\)payload\.images=images/)
  assert.match(ui,/packet\.current=JSON\.stringify\(payload\)/)
  assert.match(ui,/api\(intake\.adviceOnly\?"advice":"plan",\{text:packet\.current/)
  assert.match(ui,/api\("activate",\{text:packet\.current/)
  assert.match(ui,/if\(imageFiles\.length&&!window\.confirm\(/)
  assert.match(ui,/图片会随步骤派发提供给当时获授权、支持图像的模型服务/)
  assert.match(ui,/if\(imageIds\.current\.length&&!window\.confirm\("确认并启用？"\)\)/)
  assert.match(ui,/不会发送给 Muse 规划模型/)
  assert.match(ui,/无合适图像线路时任务等待，不自动扩大授权/)
  assert.match(ui,/if\(images\.length\)payload\.images=images/)
})

test("无图片时沿用原始输入和手机文本 files；清空时移除图片与 packet 状态",()=>{
  assert.match(ui,/if\(images\.length\|\|intake\.slots\)\{[\s\S]*const payload:Record<string,unknown>=\{kind:"orca\.mobile-intake",version:1,originalInput:original\}/)
  assert.match(ui,/if\(intake\.slots\)payload\.files=texts/)
  assert.match(ui,/else packet\.current=original/)
  assert.match(ui,/setImageOptIn\(false\);setImageFiles\(\[\]\);imageIds\.current=\[\];packet\.current="";upload\(\{\}\);setOriginal\(""\)/)
  assert.match(ui,/setImageOptIn\(e\.target\.checked\);setPlan\(undefined\);imageIds\.current=\[\];packet\.current="";if\(!e\.target\.checked\)setImageFiles\(\[\]\)/)
})
