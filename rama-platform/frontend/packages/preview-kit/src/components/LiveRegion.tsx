import type { HTMLAttributes, ReactNode } from "react";

export interface LiveRegionProps extends HTMLAttributes<HTMLDivElement> {
  children?: ReactNode;
  politeness?: "polite" | "assertive";
}

/** Announces asynchronous state changes to assistive technology. */
export function LiveRegion({ politeness = "polite", role, children, ...props }: LiveRegionProps) {
  return (
    <div aria-live={politeness} aria-atomic="true" role={role ?? "status"} {...props}>
      {children}
    </div>
  );
}
