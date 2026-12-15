import "./tokens.css";
import { createContext, useContext, useSyncExternalStore, type ReactNode } from "react";

export type ThemePreference = "light" | "dark" | "system";
export type ResolvedTheme = "light" | "dark";

interface ThemeContextValue {
  preference: ThemePreference;
  theme: ResolvedTheme;
}

const ThemeContext = createContext<ThemeContextValue>({ preference: "system", theme: "light" });

const DARK_QUERY = "(prefers-color-scheme: dark)";

function subscribeToSystem(onChange: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return () => {};
  }
  const mql = window.matchMedia(DARK_QUERY);
  mql.addEventListener("change", onChange);
  return () => mql.removeEventListener("change", onChange);
}

function readSystemTheme(): ResolvedTheme {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return "light";
  return window.matchMedia(DARK_QUERY).matches ? "dark" : "light";
}

function readServerTheme(): ResolvedTheme {
  return "light";
}

export interface ThemeProviderProps {
  preference?: ThemePreference;
  children: ReactNode;
}

/**
 * Resolves the theme and exposes it to every preview component.
 * Renders a wrapper with `data-theme`, which the CSS tokens key off.
 */
export function ThemeProvider({ preference = "system", children }: ThemeProviderProps) {
  const system = useSyncExternalStore(subscribeToSystem, readSystemTheme, readServerTheme);
  const theme: ResolvedTheme = preference === "system" ? system : preference;

  return (
    <ThemeContext.Provider value={{ preference, theme }}>
      <div className="pk-theme" data-theme={theme}>
        {children}
      </div>
    </ThemeContext.Provider>
  );
}

/** Current resolved theme. Outside a provider it returns "light". */
export function useTheme(): ThemeContextValue {
  return useContext(ThemeContext);
}
