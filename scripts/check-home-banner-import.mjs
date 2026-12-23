import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"

const read = path => readFile(new URL(path, import.meta.url), "utf8")
const [externals, top] = await Promise.all([
  read("../src/app/externals.ts"), read("../src/app/chat-home-top.tsx"),
])

// 从组件定义经公共入口到总览，最后检查相邻横幅顺序。
export function checkHomeBanner(name, source, previous) {
  assert.ok(externals.includes(`export { ${name} } from "../${source}";`), source)
  const names = top.match(/import \{([^}]*)\} from "\.\/externals"/)?.[1].split(",").map(s => s.trim())
  assert.ok(names?.includes(name), name)
  assert.match(top, new RegExp(`<${previous} />\\s+<${name} />`))
}
