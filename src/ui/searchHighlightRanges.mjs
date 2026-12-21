/**
 * Return non-overlapping match ranges in the original UTF-16 string while
 * matching with JavaScript's case-insensitive lowercase semantics.
 * Lowercase mappings can expand (for example U+0130 İ → i + combining dot),
 * so offsets in the normalized string must not be used to slice the source.
 */
export function searchHighlightRanges(text, query) {
  const needle = query.trim().toLowerCase()
  if (!needle || !text) return []

  const hay = text.toLowerCase()
  const sourceStarts = []
  const sourceEnds = []
  let sourceOffset = 0
  for (const character of text) {
    const lowered = character.toLowerCase()
    for (let i = 0; i < lowered.length; i++) {
      sourceStarts.push(sourceOffset)
      sourceEnds.push(sourceOffset + character.length)
    }
    sourceOffset += character.length
  }

  // Contextual lowercase rules may change a character's value, but not its
  // UTF-16 length. If a future runtime ever violates that assumption, skip
  // highlights rather than slice and mark the wrong source characters.
  if (sourceStarts.length !== hay.length) return []

  const ranges = []
  let from = 0
  let index = hay.indexOf(needle, from)
  while (index !== -1) {
    const start = sourceStarts[index]
    const end = sourceEnds[index + needle.length - 1]
    const previous = ranges[ranges.length - 1]
    if (previous && start <= previous.end) previous.end = Math.max(previous.end, end)
    else ranges.push({ start, end })
    from = index + needle.length
    index = hay.indexOf(needle, from)
  }
  return ranges
}
