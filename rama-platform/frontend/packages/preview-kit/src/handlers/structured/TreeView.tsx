import { useState } from "react";
import styles from "./TreeView.module.css";

interface TreeViewProps {
  value: unknown;
}

/** Collapsible tree for parsed JSON, YAML, or TOML. Nodes below depth 2 start collapsed. */
export function TreeView({ value }: TreeViewProps) {
  return (
    <ul className={styles.tree} aria-label="Parsed document">
      <TreeNode label={null} value={value} depth={0} />
    </ul>
  );
}

interface TreeNodeProps {
  label: string | null;
  value: unknown;
  depth: number;
}

function TreeNode({ label, value, depth }: TreeNodeProps) {
  const [expanded, setExpanded] = useState(depth < 2);

  if (!isContainer(value)) {
    return (
      <li className={styles.leaf}>
        {label !== null && <span className={styles.key}>{label}: </span>}
        <span className={styles.value}>{formatLeaf(value)}</span>
      </li>
    );
  }

  const entries = Object.entries(value);
  const summary = Array.isArray(value) ? `[${entries.length}]` : `{${entries.length}}`;

  return (
    <li>
      <button
        type="button"
        className={styles.toggle}
        aria-expanded={expanded}
        onClick={() => setExpanded((e) => !e)}
      >
        <span aria-hidden="true">{expanded ? "▾" : "▸"}</span>
        {label !== null && <span className={styles.key}>{label}</span>}
        <span className={styles.muted}>{summary}</span>
      </button>
      {expanded && (
        <ul className={styles.list} role="group">
          {entries.map(([key, child]) => (
            <TreeNode key={key} label={key} value={child} depth={depth + 1} />
          ))}
        </ul>
      )}
    </li>
  );
}

function isContainer(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !(value instanceof Date);
}

function formatLeaf(value: unknown): string {
  if (value instanceof Date) return value.toISOString();
  if (typeof value === "string") return JSON.stringify(value);
  return String(value);
}
