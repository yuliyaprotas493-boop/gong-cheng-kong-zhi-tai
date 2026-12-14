// Copied verbatim from dsh-context (https://github.com/bowenliang123/dsh-context),
// src/client/overscroll.ts, commit 3bf5525, version 0.78.2. Apache License 2.0 — see LICENSE
// in this directory and README.md for the adaptation log. Do not edit;
// re-copy to update.
export function containHorizontalOverscroll(el: HTMLElement): () => void {
  const onWheel = (e: WheelEvent): void => {
    if (Math.abs(e.deltaX) <= Math.abs(e.deltaY)) return
    const atStart = e.deltaX < 0 && el.scrollLeft <= 0
    const atEnd = e.deltaX > 0 && el.scrollLeft + el.clientWidth >= el.scrollWidth - 1
    if (atStart || atEnd) e.preventDefault()
  }
  el.addEventListener('wheel', onWheel, { passive: false })
  return () => { el.removeEventListener('wheel', onWheel) }
}
