/** True when `path` is one of the selected paths, or sits inside a selected folder. */
export function isWanted(path: string, wanted: ReadonlySet<string>): boolean {
  for (const w of wanted) {
    if (path === w || path.startsWith(`${w}/`)) return true;
  }
  return false;
}
