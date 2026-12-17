import artifactPolicy from "../shared/orca-artifact-policy.json" with { type: "json" }

export const TEXT_PREVIEW_EXTENSIONS = new Set(artifactPolicy.textPreviewExtensions)

export function previewExtension(name) {
  return name.split(".").pop()?.toLowerCase() || ""
}

export function canPreviewText(name) {
  const ext = previewExtension(name)
  return TEXT_PREVIEW_EXTENSIONS.has(ext)
}

export function textPreview(bytes, limit = 65536) {
  const truncated = bytes.byteLength > limit
  return { text: new TextDecoder("utf-8").decode(bytes.subarray(0, limit)), truncated }
}
