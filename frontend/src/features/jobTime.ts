/** SQLite API timestamps without an offset still represent server UTC. */
export function utcTimestampMillis(value: string): number {
  const naiveIso = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?$/;
  return Date.parse(naiveIso.test(value) ? `${value}Z` : value);
}

export function elapsedJobSeconds(createdAt: string | null | undefined, now = Date.now()): number {
  if (!createdAt) return 0;
  const started = utcTimestampMillis(createdAt);
  return Number.isFinite(started) ? Math.max(0, Math.floor((now - started) / 1000)) : 0;
}
