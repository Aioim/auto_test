/** Run-status polling policy shared by the controller and its unit tests. */

export const POLL_MS = 1200
export const POLL_FAILURE_LIMIT = 4

const POLL_RETRY_MAX_MS = 10_000

/** Delay before retrying after `failures` consecutive status-read errors. */
export function pollRetryDelay(failures: number): number {
  const attempt = Math.max(1, Math.floor(failures))
  return Math.min(POLL_MS * 2 ** (attempt - 1), POLL_RETRY_MAX_MS)
}

/** A missing run is terminal; every other read error is worth retrying. */
export function isTerminalPollFailure(code: string): boolean {
  return code === "E_RUN_NOT_FOUND"
}
