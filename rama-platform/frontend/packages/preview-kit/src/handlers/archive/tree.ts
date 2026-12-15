import type { ArchiveEntry } from "./types";

export interface TreeNode {
  /** Display name. A file that shares its path with a folder is suffixed "(file)". */
  name: string;
  /** Real archive path, used for selection and extraction. Folders have no trailing slash. */
  path: string;
  isDirectory: boolean;
  size: number;
  children: TreeNode[];
}

/**
 * Converts the flat list into a tree. Folders are inferred from paths when the archive
 * omits them. The walk is iterative, so deep paths can't overflow the call stack.
 *
 * When a file and a folder claim the same path, the folder keeps its place and the
 * file is labeled "(file)". Both stay reachable, and each keeps its real path.
 */
export function buildTree(entries: readonly ArchiveEntry[]): TreeNode {
  const root: TreeNode = { name: "", path: "", isDirectory: true, size: 0, children: [] };
  const folders = new Map<string, TreeNode>([["", root]]);

  // Every ancestor of any entry is a folder. Collect them first to spot collisions.
  const folderPaths = new Set<string>();
  for (const entry of entries) {
    const segments = entry.path.split("/");
    const limit = entry.isDirectory ? segments.length : segments.length - 1;
    let prefix = "";
    for (let i = 0; i < limit; i++) {
      prefix = i === 0 ? segments[0]! : `${prefix}/${segments[i]}`;
      folderPaths.add(prefix);
    }
  }

  const ensureFolder = (path: string): TreeNode => {
    const existing = folders.get(path);
    if (existing) return existing;
    const segments = path.split("/");
    let parent = root;
    let current = "";
    for (const segment of segments) {
      current = current ? `${current}/${segment}` : segment;
      let node = folders.get(current);
      if (!node) {
        node = { name: segment, path: current, isDirectory: true, size: 0, children: [] };
        parent.children.push(node);
        folders.set(current, node);
      }
      parent = node;
    }
    return parent;
  };

  for (const entry of entries) {
    if (entry.isDirectory) {
      ensureFolder(entry.path);
      continue;
    }
    const slash = entry.path.lastIndexOf("/");
    const parent = slash < 0 ? root : ensureFolder(entry.path.slice(0, slash));
    const baseName = entry.path.slice(slash + 1);
    const collides = folderPaths.has(entry.path);
    parent.children.push({
      name: collides ? `${baseName} (file)` : baseName,
      path: entry.path,
      isDirectory: false,
      size: entry.size,
      children: [],
    });
  }

  sortTree(root);
  return root;
}

/** Sorts folders first, then by name, at every level. Iterative for the same reason as above. */
function sortTree(root: TreeNode): void {
  const stack: TreeNode[] = [root];
  while (stack.length > 0) {
    const node = stack.pop()!;
    node.children.sort((a, b) => {
      if (a.isDirectory !== b.isDirectory) return a.isDirectory ? -1 : 1;
      return a.name.localeCompare(b.name);
    });
    for (const child of node.children) {
      if (child.isDirectory) stack.push(child);
    }
  }
}
