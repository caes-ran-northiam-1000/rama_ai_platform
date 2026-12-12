import type { ArchiveEntry } from "./types";

export interface TreeNode {
  name: string;
  path: string;
  isDirectory: boolean;
  size: number;
  children: TreeNode[];
}

/** Converts the flat list into a tree. Folders are inferred from paths when the archive omits them. */
export function buildTree(entries: readonly ArchiveEntry[]): TreeNode {
  const root: TreeNode = { name: "", path: "", isDirectory: true, size: 0, children: [] };
  const byPath = new Map<string, TreeNode>([["", root]]);

  const ensureDir = (path: string): TreeNode => {
    const existing = byPath.get(path);
    if (existing) return existing;
    const slash = path.lastIndexOf("/");
    const parent = ensureDir(slash < 0 ? "" : path.slice(0, slash));
    const node: TreeNode = {
      name: path.slice(slash + 1),
      path,
      isDirectory: true,
      size: 0,
      children: [],
    };
    parent.children.push(node);
    byPath.set(path, node);
    return node;
  };

  for (const entry of entries) {
    if (entry.isDirectory) {
      ensureDir(entry.path);
      continue;
    }
    const slash = entry.path.lastIndexOf("/");
    const parent = ensureDir(slash < 0 ? "" : entry.path.slice(0, slash));
    parent.children.push({
      name: entry.path.slice(slash + 1),
      path: entry.path,
      isDirectory: false,
      size: entry.size,
      children: [],
    });
  }

  sortTree(root);
  return root;
}

function sortTree(node: TreeNode): void {
  node.children.sort((a, b) => {
    if (a.isDirectory !== b.isDirectory) return a.isDirectory ? -1 : 1;
    return a.name.localeCompare(b.name);
  });
  node.children.forEach((child) => {
    if (child.isDirectory) sortTree(child);
  });
}
