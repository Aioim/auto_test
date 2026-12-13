/**
 * Debounce a rapidly changing value (search boxes, sliders).
 *
 * The search input keeps its own immediate display value; filtering reads the
 * debounced copy so one keystroke does not re-filter and re-sort every group.
 */

import * as React from "react"

export function useDebouncedValue<T>(value: T, delayMs = 150): T {
  const [debounced, setDebounced] = React.useState(value)
  React.useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delayMs)
    return () => window.clearTimeout(timer)
  }, [value, delayMs])
  return debounced
}
