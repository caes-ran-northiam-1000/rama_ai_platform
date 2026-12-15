// @vitest-environment node
import { describe, expect, it } from "vitest";
import { zipSync, strToU8 } from "fflate";
import { checkPath, checkSizes, LIMITS, ArchiveLimitError } from "../src/handlers/archive/safety";
import { extractZipSafely, listZip } from "../src/handlers/archive/zipLimits";
import { buildTree, type TreeNode } from "../src/handlers/archive/tree";

/** Finds every little-endian u32 `needle` and overwrites it with `value`. */
function patchU32(bytes: Uint8Array, offset: number, value: number): void {
  new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength).setUint32(offset, value, true);
}

/**
 * Builds a ZIP whose local and central headers claim a small uncompressed size, while the
 * compressed data inflates to `realSize` bytes. This is what a crafted bomb looks like.
 */
function lyingZip(realSize: number, claimedSize: number): Uint8Array {
  const zip = zipSync({ "payload.bin": new Uint8Array(realSize) }, { level: 9 });
  const view = new DataView(zip.buffer, zip.byteOffset, zip.byteLength);
  for (let i = 0; i < zip.length - 4; i++) {
    const sig = view.getUint32(i, true);
    if (sig === 0x04034b50 || sig === 0x02014b50) {
      patchU32(zip, i + 22, claimedSize); // uncompressed size (local at +22, central at +24 below)
    }
    if (sig === 0x02014b50) patchU32(zip, i + 24, claimedSize);
  }
  return zip;
}

describe("path checks", () => {
  it.each([
    ["../secret.txt", "path escapes the archive"],
    ["a/../../etc/passwd", "path escapes the archive"],
    ["/etc/passwd", "absolute path"],
    ["C:/Windows/system.ini", "absolute path"],
    ["..\\..\\evil.dll", "path escapes the archive"],
    ["bad\0name.txt", "contains a NUL byte"],
    ["./", "empty path"],
  ])("rejects %s", (raw, reason) => {
    expect(checkPath(raw)).toEqual({ ok: false, reason });
  });

  it("normalizes safe paths", () => {
    expect(checkPath("./docs//readme.md")).toEqual({ ok: true, path: "docs/readme.md" });
    expect(checkPath("folder\\file.txt")).toEqual({ ok: true, path: "folder/file.txt" });
  });
});

describe("size checks", () => {
  it("treats a zero compressed size with content as inconsistent", () => {
    expect(checkSizes(100, 0)).toEqual({ ok: false, reason: "inconsistent compressed size" });
  });

  it("allows empty files and stored entries", () => {
    expect(checkSizes(0, 0).ok).toBe(true);
    expect(checkSizes(500, 500).ok).toBe(true);
  });

  it("rejects an implausible compression ratio on large entries", () => {
    expect(checkSizes(LIMITS.maxRatio * 10 * 1000, 1000)).toEqual({
      ok: false,
      reason: "suspicious compression ratio",
    });
  });

  it("does not apply the ratio check to small entries", () => {
    // Four kilobytes of zeros compress far beyond the ratio, but cannot do real harm
    expect(checkSizes(4096, 20).ok).toBe(true);
  });
});

describe("zip extraction", () => {
  const zip = zipSync({
    "docs/readme.md": strToU8("hello"),
    "docs/nested/deep.txt": strToU8("deep"),
    "other/skip.txt": strToU8("skip"),
  });

  it("lists entries without decompressing them", () => {
    const listing = listZip(zip);
    expect(listing.entries.map((e) => e.path).sort()).toEqual([
      "docs/nested/deep.txt",
      "docs/readme.md",
      "other/skip.txt",
    ]);
    expect(listing.rejected).toEqual([]);
  });

  it("extracts only the requested files and folders", () => {
    const { files } = extractZipSafely(zip, ["docs"]);
    expect(files.map((f) => f.path).sort()).toEqual(["docs/nested/deep.txt", "docs/readme.md"]);
    expect(new TextDecoder().decode(files.find((f) => f.path === "docs/readme.md")!.bytes)).toBe("hello");
  });

  it("never writes a path that escapes the archive, even when requested", () => {
    const hostile = zipSync({ "../outside.txt": strToU8("x"), "safe.txt": strToU8("y") });
    const { files } = extractZipSafely(hostile, ["../outside.txt", "safe.txt"]);
    expect(files.map((f) => f.path)).toEqual(["safe.txt"]);
  });

  it("stops a bomb whose headers lie about its size, at the first excess real byte", () => {
    // Claims 1 KB, but inflates to 3 MB of zeros
    const bomb = lyingZip(3 * 1024 * 1024, 1024);
    const limits = { ...LIMITS, maxEntryBytes: 1024 * 1024, maxTotalBytes: 2 * 1024 * 1024 };
    expect(() => extractZipSafely(bomb, ["payload.bin"], limits)).toThrow(ArchiveLimitError);
  });

  it("enforces the total limit across entries", () => {
    const many = zipSync({
      "a.bin": new Uint8Array(600 * 1024),
      "b.bin": new Uint8Array(600 * 1024),
    });
    const limits = { ...LIMITS, maxTotalBytes: 1024 * 1024 };
    expect(() => extractZipSafely(many, ["a.bin", "b.bin"], limits)).toThrow(ArchiveLimitError);
  });

  it("extracts a legitimate file within limits", () => {
    const { files } = extractZipSafely(zipSync({ "ok.bin": new Uint8Array(4096) }), ["ok.bin"]);
    expect(files[0]!.bytes.length).toBe(4096);
  });
});

describe("tree building", () => {
  const entry = (path: string, isDirectory = false, size = 0) => ({
    path, isDirectory, size, compressedSize: size, modified: null,
  });

  const names = (node: TreeNode): string[] => node.children.map((c) => `${c.isDirectory ? "d" : "f"}:${c.name}`);

  it("infers folders from paths and sorts folders first", () => {
    const tree = buildTree([entry("b.txt", false, 1), entry("src/a.ts", false, 2), entry("docs/", true)]);
    expect(names(tree)).toEqual(["d:docs", "d:src", "f:b.txt"]);
  });

  it("labels a file that shares a path with a folder, and keeps both reachable", () => {
    const tree = buildTree([entry("data", false, 5), entry("data/inner.txt", false, 3)]);
    const data = tree.children.find((c) => c.isDirectory)!;
    expect(data.name).toBe("data");
    expect(data.children.map((c) => c.path)).toEqual(["data/inner.txt"]);
    const file = tree.children.find((c) => !c.isDirectory)!;
    expect(file.name).toBe("data (file)");
    expect(file.path).toBe("data");
  });

  it("rejects paths nested beyond the depth limit", () => {
    const path = Array.from({ length: 200 }, (_, i) => `d${i}`).join("/") + "/x.txt";
    expect(checkPath(path)).toEqual({ ok: false, reason: "path is nested too deeply" });
  });

  it("builds trees at the maximum depth without overflowing the stack", () => {
    const depth = LIMITS.maxPathDepth;
    const path = Array.from({ length: depth }, (_, i) => `d${i}`).join("/") + "/leaf.txt";
    const tree = buildTree([entry(path, false, 1)]);
    let node = tree;
    let levels = 0;
    while (node.children.length > 0 && node.children[0]!.isDirectory) {
      node = node.children[0]!;
      levels++;
    }
    expect(levels).toBe(depth);
    expect(node.children[0]!.name).toBe("leaf.txt");
  });
});
