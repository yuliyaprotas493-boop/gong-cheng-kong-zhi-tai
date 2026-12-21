import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"
import {filtersToRevealTask} from "../src/dsh/taskBoardFocus.mjs"

const source=await readFile(new URL("../src/dsh/components/taskBoard.tsx",import.meta.url),"utf8")
const task={key:"blocker-1",subject:"前置任务：检查部署",status:"pending",ownerKey:"尚书",ownerLabel:"尚书"}

test("依赖聚焦会清除搜索、状态和共享负责人中确实隐藏目标的筛选",()=>{
  assert.deepEqual(filtersToRevealTask(task,{query:"发布",status:"completed",ownerFilter:"工部"}),{
    clearQuery:true,clearStatus:true,clearOwner:true,
  })
})

test("目标已符合的筛选保持不变，只清理会隐藏目标的搜索词",()=>{
  assert.deepEqual(filtersToRevealTask(task,{query:"部署",status:"pending",ownerFilter:"尚书"}),{
    clearQuery:false,clearStatus:false,clearOwner:false,
  })
  assert.deepEqual(filtersToRevealTask(task,{query:"another",status:"pending",ownerFilter:"尚书"}),{
    clearQuery:true,clearStatus:false,clearOwner:false,
  })
})

test("不活跃或匹配目标的筛选不会因依赖聚焦被重置",()=>{
  assert.deepEqual(filtersToRevealTask(task,{query:"",status:"all",ownerFilter:null}),{
    clearQuery:false,clearStatus:false,clearOwner:false,
  })
})

test("TaskBoard 应先按目标匹配重置筛选，再设置依赖焦点",()=>{
  const focus=source.slice(source.indexOf("const flashTask ="),source.indexOf("const ownerSessionId ="))
  assert.match(focus,/filtersToRevealTask\(target/)
  assert.match(focus,/if \(reset\.clearQuery\) setQuery\(''\)/)
  assert.match(focus,/if \(reset\.clearStatus\) setStatus\('all'\)/)
  assert.match(focus,/if \(reset\.clearOwner\) props\.onOwnerFilter\(null\)/)
  assert.ok(focus.indexOf("setStatus('all')") < focus.indexOf("props.onFocusTask(alreadyFocused ? null : id)"))
})
