// Compile the actual entry with the locked Vite/Oxc toolchain. In-memory
// output avoids temporary files and excludes the production release plugin.
import {build} from "vite"
import {fileURLToPath} from "node:url"

export async function loadWebTestModule(entry, plugins = []) {
  const [{output}] = await build({
    configFile: false, publicDir: false, envFile: false, logLevel: "error", plugins,
    build: {
      target: "es2022", write: false, minify: false,
      lib: {entry: fileURLToPath(new URL(entry, import.meta.url)), formats: ["es"]},
      rollupOptions: {output: {inlineDynamicImports: true}},
    },
  })
  const chunks = output.filter(x => x.type === "chunk")
  if (chunks.length !== 1 || !chunks[0].isEntry) throw new Error("Expected a single test entry")
  return import("data:text/javascript;base64," + Buffer.from(chunks[0].code).toString("base64"))
}
