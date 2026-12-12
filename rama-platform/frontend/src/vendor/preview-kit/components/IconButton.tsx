import type { ButtonHTMLAttributes, ReactNode } from "react";

export interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  /** Accessible name for the icon-only action. */
  label: string;
  children: ReactNode;
}

export function IconButton({ label, children, type = "button", ...props }: IconButtonProps) {
  return (
    <button type={type} aria-label={label} title={label} {...props}>
      <span aria-hidden="true">{children}</span>
    </button>
  );
}
