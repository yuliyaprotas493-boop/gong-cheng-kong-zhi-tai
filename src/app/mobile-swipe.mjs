// Page-level touch navigation must not steal horizontal drags from a genuinely
// scrollable child (for example, the mobile task owner-filter chip rail).
/**
 * @param {HTMLElement | null} target
 * @param {HTMLElement | null} boundary
 * @param {(element: HTMLElement) => Pick<CSSStyleDeclaration, "overflowX">} getStyle
 */
export function hasScrollableHorizontalAncestor(target, boundary, getStyle) {
  for (let element = target; element && element !== boundary; element = element.parentElement) {
    const overflowX = getStyle(element)?.overflowX ?? "";
    if (
      element.scrollWidth > element.clientWidth &&
      /^(auto|scroll|overlay)$/.test(overflowX)
    ) {
      return true;
    }
  }
  return false;
}
