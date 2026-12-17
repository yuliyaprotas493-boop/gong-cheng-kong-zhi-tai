export const TEXT_PREVIEW_EXTENSIONS = new Set([
  "log", "json", "csv", "yaml", "yml", "toml", "xml", "html", "css", "js", "jsx", "ts", "tsx", "py", "go", "rs", "sh", "sql", "java", "kt", "swift", "rb", "php", "vue", "svelte", "cs", "scala", "pl", "r", "m", "env", "conf", "properties", "gradle", "diff", "patch",
])

export function previewExtension(name) {
  return name.split(".").pop()?.toLowerCase() || ""
}

export function canPreviewText(name) {
  const ext = previewExtension(name)
  return ext === "md" || ext === "txt" || TEXT_PREVIEW_EXTENSIONS.has(ext)
}

export function textPreview(bytes, limit = 65536) {
  const truncated = bytes.byteLength > limit
  return { text: new TextDecoder("utf-8").decode(bytes.subarray(0, limit)), truncated }
}
