/**
 * Resolve the previous in-app route from the route id stack.
 * @template T
 * @param {number[]} routeStack
 * @param {number} currentRouteId
 * @param {Map<number, T>} routeViews
 * @returns {T | undefined}
 */
export function previousRouteView(routeStack, currentRouteId, routeViews) {
  const currentIndex = routeStack.lastIndexOf(currentRouteId);
  if (currentIndex <= 0) return undefined;
  return routeViews.get(routeStack[currentIndex - 1]);
}

// history.back() completes asynchronously. Ignore repeated taps until popstate
// has delivered the previous view, otherwise two taps can skip an entire task.
export function requestTaskReturn({ routeStack, currentRouteId, routeViews, pending, openView }) {
  if (pending.current) return;
  const previousView = previousRouteView(routeStack, currentRouteId, routeViews);
  if (previousView) pending.current = true;
  openView(previousView ?? { kind: "tasks" }, true);
}
