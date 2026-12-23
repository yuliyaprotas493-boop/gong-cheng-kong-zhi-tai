import test from "node:test"
import assert from "node:assert/strict"
import {createElement} from "react"
import {renderToStaticMarkup} from "react-dom/server"
import {loadWebTestModule} from "./load-web-test-module.mjs"

const {GoalCosts, formatMicros, GoalProgress} = await loadWebTestModule("../src/ui/GoalProgress.tsx")
const render = budget => renderToStaticMarkup(createElement(GoalCosts, {budget}))
const pending = {state:"recorded", unit:"CNY", pendingCount:1, heldMicros:"800000", settledCount:0, spentMicros:null}

test("keeps one micro-unit and large exact amounts", () => {
  assert.equal(formatMicros("1","CNY"), "0.000001 元")
  assert.equal(formatMicros("9007199254740993","USD"), "9007199254.740993 美元")
  assert.equal(formatMicros("0","CREDIT"), "0 额度")
  for(const bad of ["", 0, null, "01", "-1", "1e6", "0.1"]) assert.equal(formatMicros(bad,"CNY"), null)
  assert.equal(formatMicros("1","constructor"), null)
})

test("does not turn disabled, unknown or inconsistent billing into a zero", () => {
  assert.equal(render(undefined),"")
  assert.match(render({state:"empty"}),/暂无费用记录/)
  for(const item of [{state:"unavailable"}, {...pending,spentMicros:"0"}, {...pending,heldMicros:"0"},
    {...pending,settledCount:1}, {...pending,pendingCount:-1}, {...pending,unit:"X"}]){
    const html = render(item)
    assert.match(html,/无法核对/)
    assert.doesNotMatch(html,/已核账|已预留/)
  }
})

test("progress renders verified charges separately from pending holds", () => {
  assert.doesNotMatch(render(pending),/已核账/)
  const budget={...pending,settledCount:2,spentMicros:"340000"}
  const detail={steps:[{},{}], status:{dispatchCount:2,budget},maxDispatches:5,
    lanes:16, expiresAt:1800000000,bounds:"仅研究",acceptance:"核对原件",repairLimit:1,replanLimit:2}
  const html=renderToStaticMarkup(createElement(GoalProgress, {detail,accepted:1}))
  for(const value of ["已审 1/2 步","已预留 0.8 元","已核账 0.34 元","并发上限 16","派发 2/5 次","仅研究","核对原件"]) {
    assert.ok(html.includes(value),value)
  }
})
