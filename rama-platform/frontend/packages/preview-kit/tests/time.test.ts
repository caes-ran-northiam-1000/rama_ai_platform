// @vitest-environment node
import { describe, expect, it } from "vitest";
import { formatTime, parseTime, TIME_FALLBACK } from "../src/utils/time";

describe("formatTime", () => {
  it("always includes hours, so long clips don't wrap", () => {
    expect(formatTime(0)).toBe("0:00:00");
    expect(formatTime(59)).toBe("0:00:59");
    expect(formatTime(60 * 60 - 1)).toBe("0:59:59");
    expect(formatTime(3600)).toBe("1:00:00");
    expect(formatTime(75 * 60)).toBe("1:15:00");
    expect(formatTime(10 * 3600 + 5 * 60 + 7)).toBe("10:05:07");
  });

  it("floors fractional seconds rather than rounding up", () => {
    expect(formatTime(1.999)).toBe("0:00:01");
  });

  it("clamps negative values to zero", () => {
    expect(formatTime(-5)).toBe("0:00:00");
  });

  it("returns the fallback for non-finite input instead of throwing", () => {
    expect(formatTime(Number.NaN)).toBe(TIME_FALLBACK);
    expect(formatTime(Number.POSITIVE_INFINITY)).toBe(TIME_FALLBACK);
    expect(formatTime(Number.NEGATIVE_INFINITY)).toBe(TIME_FALLBACK);
    expect(formatTime(undefined as unknown as number)).toBe(TIME_FALLBACK);
  });
});

describe("parseTime", () => {
  it("accepts h:mm:ss, m:ss, and plain seconds", () => {
    expect(parseTime("1:02:03")).toBe(3723);
    expect(parseTime("2:30")).toBe(150);
    expect(parseTime("42.5")).toBe(42.5);
  });

  it("rejects out-of-range fields and non-time text", () => {
    expect(parseTime("1:75")).toBeNull();
    expect(parseTime("abc")).toBeNull();
    expect(parseTime("1:2:3:4")).toBeNull();
    expect(parseTime("")).toBeNull();
  });
});
