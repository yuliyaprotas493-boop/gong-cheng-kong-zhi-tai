// Copied verbatim from dsh-context (https://github.com/bowenliang123/dsh-context),
// src/client/lru.ts, commit 3bf5525, version 0.78.2. Apache License 2.0 — see LICENSE
// in this directory and README.md for the adaptation log. Do not edit;
// re-copy to update.
export function lruTouch<K, T>(map: Map<K, T>, key: K): void {
  const known = map.get(key)
  if (known === undefined) return
  map.delete(key)
  map.set(key, known)
}

export function lruTrim<K, T>(map: Map<K, T>, max: number): void {
  let excess = map.size - max
  if (excess <= 0) return
  for (const key of map.keys()) {
    if (excess <= 0) break
    map.delete(key)
    excess--
  }
}
