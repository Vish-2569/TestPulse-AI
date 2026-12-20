/** Display formatting. Every helper returns "—" for a missing value. */
export const MISSING = '—'

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

/** 45 → "45s", 102 → "1m 42s", 120 → "2m", 3780 → "1h 3m". */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return MISSING
  const total = Math.round(seconds)
  if (total < 60) return `${total}s`
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const rest = total % 60
  if (hours) return minutes ? `${hours}h ${minutes}m` : `${hours}h`
  return rest ? `${minutes}m ${rest}s` : `${minutes}m`
}

/** Test durations: 3 → "< 0.01 s", 40 → "0.04 s", 1500 → "1.5 s", 75000 → "1m 15s". */
export function formatTestDuration(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return MISSING
  // Fast unit tests often report 0–5 ms; "0.00 s" would read as "did not run".
  if (ms < 5) return '< 0.01 s'
  if (ms < 1000) return `${(ms / 1000).toFixed(2)} s`
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`
  return formatDuration(ms / 1000)
}

/** 0.666 → "67%"; digits adds decimals: (0.6667, 1) → "66.7%". */
export function formatPercent(ratio: number | null | undefined, digits = 0): string {
  if (ratio == null || !Number.isFinite(ratio)) return MISSING
  return `${(ratio * 100).toFixed(digits)}%`
}

/** A compact relative time: "just now", "5 min ago", "3 h ago", "1 day ago", "12 days ago". */
export function formatTimeAgo(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return MISSING
  const then = Date.parse(iso)
  if (Number.isNaN(then)) return MISSING
  const seconds = Math.max(0, (now - then) / 1000)
  if (seconds < 45) return 'just now'
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.round(seconds / 3600)
  if (hours < 24) return `${hours} h ago`
  const days = Math.round(seconds / 86_400)
  return days === 1 ? '1 day ago' : `${days} days ago`
}

/** "2026-12-14" (a UTC calendar day) → "14 Dec", independent of the viewer's time zone. */
export function formatDay(isoDate: string): string {
  const [, month, day] = isoDate.split('-').map(Number)
  return `${day} ${MONTHS[month - 1]}`
}
