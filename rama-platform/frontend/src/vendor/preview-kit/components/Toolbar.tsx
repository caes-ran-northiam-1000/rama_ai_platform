import type { HTMLAttributes, ReactNode } from "react";

export interface ToolbarProps extends HTMLAttributes<HTMLDivElement> {
  label: string;
  children: ReactNode;
}

/** Semantic grouping for a row of related viewer controls. */
export function Toolbar({ label, children, ...props }: ToolbarProps) {
  return (
    <div role="toolbar" aria-label={label} {...props}>
      {children}
    </div>
  );
}
