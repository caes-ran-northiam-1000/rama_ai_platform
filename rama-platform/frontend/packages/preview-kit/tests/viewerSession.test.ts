// @vitest-environment node
import { describe, expect, it, vi } from "vitest";
import { createViewerSession } from "../src/core/viewerSession";

describe("viewer session", () => {
  it("notifies subscribers only when a value actually changes", () => {
    const session = createViewerSession();
    const listener = vi.fn();
    session.subscribe(listener);

    session.setTime(3);
    session.setTime(3); // same value, no notification
    session.setControls(null); // already null, no notification
    expect(listener).toHaveBeenCalledTimes(1);
  });

  it("returns a new snapshot object on change and the same object otherwise", () => {
    const session = createViewerSession();
    const before = session.getSnapshot();
    session.setTime(0);
    expect(session.getSnapshot()).toBe(before);
    session.setTime(1);
    expect(session.getSnapshot()).not.toBe(before);
  });

  it("ignores non-finite times", () => {
    const session = createViewerSession();
    session.setTime(5);
    session.setTime(Number.NaN);
    expect(session.getSnapshot().time).toBe(5);
  });

  it("keeps each session isolated, so controls never leak between files", () => {
    const first = createViewerSession("external");
    const second = createViewerSession("external");
    first.setControls({ page: { current: 4, total: 9, go: () => {} } });
    expect(second.getSnapshot().controls).toBeNull();
    expect(first.getSnapshot().placement).toBe("external");
  });

  it("seeks the attached media element and reports the new time", () => {
    const session = createViewerSession();
    const media = { currentTime: 0, play: vi.fn(() => Promise.resolve()) } as unknown as HTMLMediaElement;
    session.attachMedia(media);
    expect(session.getSnapshot().hasMedia).toBe(true);
    session.seek(12.5);
    expect(media.currentTime).toBe(12.5);
    expect(session.getSnapshot().time).toBe(12.5);
  });

  it("does nothing when seeking without attached media", () => {
    const session = createViewerSession();
    session.seek(10);
    expect(session.getSnapshot().time).toBe(0);
  });
});
