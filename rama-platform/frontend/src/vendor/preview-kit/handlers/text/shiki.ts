import { codeToHtml } from "shiki";
import type { ResolvedTheme } from "../../core/theme/ThemeProvider";

const EXT_TO_LANG: Record<string, string> = {
  ts: "typescript",
  tsx: "tsx",
  js: "javascript",
  jsx: "jsx",
  mjs: "javascript",
  cjs: "javascript",
  py: "python",
  rb: "ruby",
  go: "go",
  rs: "rust",
  java: "java",
  kt: "kotlin",
  swift: "swift",
  c: "c",
  h: "c",
  cc: "cpp",
  cpp: "cpp",
  hpp: "cpp",
  cs: "csharp",
  php: "php",
  sh: "bash",
  bash: "bash",
  zsh: "bash",
  ps1: "powershell",
  sql: "sql",
  css: "css",
  scss: "scss",
  less: "less",
  xml: "xml",
  ini: "ini",
  conf: "ini",
  env: "ini",
  diff: "diff",
  patch: "diff",
  csv: "text",
  tsv: "text",
  log: "text",
  txt: "text",
};

const THEMES: Record<ResolvedTheme, string> = {
  light: "github-light",
  dark: "github-dark",
};

export function languageFor(ext: string): string {
  return EXT_TO_LANG[ext] ?? "text";
}

/** Highlights code to HTML. Shiki escapes the input, so the output is safe to inject. */
export async function highlight(code: string, lang: string, theme: ResolvedTheme): Promise<string> {
  try {
    return await codeToHtml(code, { lang, theme: THEMES[theme] });
  } catch {
    // Unknown language or grammar load failure: render as plain text instead
    return codeToHtml(code, { lang: "text", theme: THEMES[theme] });
  }
}
