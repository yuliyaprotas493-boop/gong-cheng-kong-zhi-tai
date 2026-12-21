import assert from "node:assert/strict"
import { readFile } from "node:fs/promises"
import { createRequire } from "node:module"
import test from "node:test"
import vm from "node:vm"
import ts from "typescript"

const source = await readFile(new URL("../src/app/app-composer.tsx", import.meta.url), "utf8")
const require = createRequire(import.meta.url)

// 执行真实组件的键盘处理器，隔离与输入法无关的图标和其他应用依赖。
function renderComposer(sourceText, atQuery = null) {
  const compiled = ts.transpileModule(sourceText, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022,
  }}).outputText
  const module = { exports: {} }
  const index = { Avatar() {}, Icon() {}, fnLabel: (name) => name, ICON: {}, FIELDS: { sendMessage: { text: {} }, getMessages: { query: {} } } }
  // 浅执行组件仅提取键盘处理器；布局 effect 由独立的真实浏览器回归验证。
  const fakeRequire = (id) => id === "./index" ? index : id === "./externals" ? {} : id === "react" ? { ...require("react"), useLayoutEffect() {} } : require(id)
  vm.runInNewContext(compiled, { module, exports: module.exports, require: fakeRequire })
  const calls = { send: 0, open: 0, clear: 0 }
  const bag = {
    awayFromBottom: false, snap: {}, view: { kind: "bot" }, fullChat: true, chatSurface: true,
    quickOpen: false, composerMode: "send", composer: "你好", composerError: "",
    atQuery, atMatches: atQuery === null ? [] : [{ name: "agent" }],
    chiefDisplay: "小总", composerPlaceholder: "发消息", sendMessage: { isPending: false },
    displayName: (name) => name,
    doSend: () => { calls.send++ }, openSingle: () => { calls.open++ },
    setComposer: () => { calls.clear++ }, setSearchText: () => { calls.clear++ },
  }
  function find(node, type) {
    if (!node || typeof node !== "object") return null
    if (node.type === type) return node
    for (const child of [node.props?.children].flat(Infinity)) {
      const found = find(child, type)
      if (found) return found
    }
    return null
  }
  const textarea = find(module.exports.AppComposerBar({ s: bag }), "textarea")
  assert.ok(textarea, "聊天输入框应存在")
  return { handler: textarea.props.onKeyDown, calls }
}

function press(handler, { key = "Enter", shiftKey = false, isComposing = false, keyCode = 13 } = {}) {
  let prevented = false
  handler({ key, shiftKey, nativeEvent: { isComposing, keyCode }, preventDefault: () => { prevented = true } })
  return prevented
}

test("旧逻辑可复现 IME 结束事件被误判为 Enter 发送", () => {
  const oldSource = source.replace(/\s*&&\s*e\.nativeEvent\.keyCode !== 229/, "")
  const { handler, calls } = renderComposer(oldSource)
  assert.equal(press(handler, { isComposing: false, keyCode: 229 }), true)
  assert.equal(calls.send, 1)
})

test("IME 组合中及结束确认键不发送，不拦截输入法默认行为", () => {
  for (const event of [{ isComposing: true, keyCode: 13 }, { isComposing: false, keyCode: 229 }]) {
    const { handler, calls } = renderComposer(source)
    assert.equal(press(handler, event), false)
    assert.equal(calls.send, 0)
  }
})

test("普通 Enter 仍发送，Shift+Enter 和其他按键不发送", () => {
  const { handler, calls } = renderComposer(source)
  assert.equal(press(handler), true)
  assert.equal(calls.send, 1)
  assert.equal(press(handler, { shiftKey: true }), false)
  assert.equal(press(handler, { key: "a", keyCode: 65 }), false)
  assert.equal(calls.send, 1)
})

test("输入 @ 时 IME 确认不误打开联系人，普通 Enter 仍可选人", () => {
  const { handler, calls } = renderComposer(source, "agent")
  assert.equal(press(handler, { isComposing: false, keyCode: 229 }), false)
  assert.equal(calls.open, 0)
  assert.equal(calls.clear, 0)
  assert.equal(press(handler), true)
  assert.equal(calls.open, 1)
  assert.equal(calls.clear, 2)
  assert.equal(calls.send, 0)
})
