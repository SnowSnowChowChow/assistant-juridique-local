import { describe, expect, it, vi } from "vitest";
import { elapsedJobSeconds, utcTimestampMillis } from "./jobTime";

describe("UTC job clock", () => {
  it("does not add two hours in a French browser to a new SQLite job", () => {
    vi.stubEnv("TZ", "Europe/Paris");
    try {
      const now = Date.parse("2026-10-05T14:32:13Z");
      expect(new Date(now).getTimezoneOffset()).toBe(-120);
      expect(elapsedJobSeconds("2026-10-05T14:32:02.715166", now)).toBe(10);
    } finally { vi.unstubAllEnvs(); }
  });

  it.each(["2026-10-05T14:32:02Z", "2026-10-05T16:32:02+02:00", "2026-10-05T16:32:02+0200"])(
    "preserves the explicit timezone in %s", (stamp) => {
      expect(utcTimestampMillis(stamp)).toBe(Date.parse("2026-10-05T14:32:02Z"));
    },
  );

  it("uses actual elapsed time after a background pause or a resumed job", () => {
    expect(elapsedJobSeconds("2026-10-05T14:32:02", Date.parse("2026-10-05T14:37:12Z"))).toBe(310);
  });

  it("keeps missing, invalid and future timestamps from breaking the counter", () => {
    const now = Date.parse("2026-10-05T14:32:02Z");
    expect(elapsedJobSeconds(null, now)).toBe(0);
    expect(elapsedJobSeconds("invalid", now)).toBe(0);
    expect(elapsedJobSeconds("2026-10-05T14:32:12", now)).toBe(0);
  });
});
