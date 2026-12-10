import DOMPurify from 'dompurify'

/**
 * highlight.ts — lazy highlight.js wrapper for chat code blocks.
 * Registers a curated language set once, sanitizes the HTML output, and falls
 * back to escaped plain text so a bad block can never break the message.
 */
interface HljsApi {
  highlight: (code: string, opts: { language: string; ignoreIllegals: boolean }) => { value: string }
  highlightAuto: (code: string) => { value: string }
  getLanguage: (name: string) => unknown
  registerLanguage: (name: string, lang: unknown) => void
}

let hljsPromise: Promise<HljsApi> | null = null

const LANGUAGE_NAMES = [
  'bash', 'c', 'cpp', 'css', 'diff', 'go', 'java', 'javascript', 'json',
  'markdown', 'python', 'rust', 'sql', 'typescript', 'xml', 'yaml',
] as const

function loadHljs(): Promise<HljsApi> {
  if (!hljsPromise) {
    // Static specifiers only — Vite cannot bundle a template-literal import().
    hljsPromise = Promise.all([
      import('highlight.js/lib/core'),
      import('highlight.js/lib/languages/bash'), import('highlight.js/lib/languages/c'),
      import('highlight.js/lib/languages/cpp'), import('highlight.js/lib/languages/css'),
      import('highlight.js/lib/languages/diff'), import('highlight.js/lib/languages/go'),
      import('highlight.js/lib/languages/java'), import('highlight.js/lib/languages/javascript'),
      import('highlight.js/lib/languages/json'), import('highlight.js/lib/languages/markdown'),
      import('highlight.js/lib/languages/python'), import('highlight.js/lib/languages/rust'),
      import('highlight.js/lib/languages/sql'), import('highlight.js/lib/languages/typescript'),
      import('highlight.js/lib/languages/xml'), import('highlight.js/lib/languages/yaml'),
    ]).then(([core, ...languages]) => {
      const hljs = core.default as HljsApi
      LANGUAGE_NAMES.forEach((name, i) => hljs.registerLanguage(name, languages[i]!.default))
      return hljs
    }).catch((err) => {
      hljsPromise = null
      throw err
    })
  }
  return hljsPromise
}

const ALIASES: Record<string, string> = {
  js: 'javascript', jsx: 'javascript', mjs: 'javascript', cjs: 'javascript',
  ts: 'typescript', tsx: 'typescript', typescript: 'typescript',
  py: 'python', python: 'python', python3: 'python',
  sh: 'bash', bash: 'bash', shell: 'bash', zsh: 'bash', console: 'bash',
  sql: 'sql', postgres: 'sql', postgresql: 'sql', mysql: 'sql', sqlite: 'sql',
  json: 'json', jsonc: 'json', json5: 'json',
  css: 'css', scss: 'css', less: 'css',
  html: 'xml', xml: 'xml', svg: 'xml', vue: 'xml', markup: 'xml',
  yaml: 'yaml', yml: 'yaml', toml: 'yaml',
  diff: 'diff', patch: 'diff',
  go: 'go', golang: 'go', rust: 'rust', rs: 'rust',
  java: 'java', kt: 'java', kotlin: 'java', cs: 'java', csharp: 'java',
  scala: 'java', swift: 'java', dart: 'java',
  c: 'c', h: 'c', cpp: 'cpp', 'c++': 'cpp', cc: 'cpp', hpp: 'cpp',
  md: 'markdown', markdown: 'markdown',
}

export const MAX_HIGHLIGHT_CHARS = 200_000

export function escapeHtml(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

export function canHighlight(language: string): boolean {
  const key = language.trim().toLowerCase()
  return !!key && key !== 'text' && key !== 'txt' && key !== 'plain'
}

/** Returns sanitized highlight.js HTML, or escaped source when highlighting is unavailable. */
export async function highlightCode(code: string, language: string): Promise<string> {
  if (!code) return ''
  if (code.length > MAX_HIGHLIGHT_CHARS) return escapeHtml(code)
  const key = language.trim().toLowerCase()
  if (!canHighlight(key)) return escapeHtml(code)
  try {
    const hljs = await loadHljs()
    const selected = ALIASES[key] ?? key
    const result = hljs.getLanguage(selected)
      ? hljs.highlight(code, { language: selected, ignoreIllegals: true })
      : hljs.highlightAuto(code)
    return DOMPurify.sanitize(result.value, { ALLOWED_TAGS: ['span'], ALLOWED_ATTR: ['class'] })
  } catch {
    return escapeHtml(code)
  }
}

const NAMES: Record<string, string> = {
  js: 'JavaScript', javascript: 'JavaScript', jsx: 'JSX', ts: 'TypeScript', tsx: 'TSX',
  typescript: 'TypeScript', py: 'Python', python: 'Python', sh: 'Shell', bash: 'Bash',
  zsh: 'Zsh', shell: 'Shell', console: 'Shell', sql: 'SQL', postgres: 'PostgreSQL',
  mysql: 'MySQL', sqlite: 'SQLite', json: 'JSON', css: 'CSS', scss: 'SCSS', less: 'Less',
  html: 'HTML', xml: 'XML', svg: 'SVG', vue: 'Vue', yaml: 'YAML', yml: 'YAML', toml: 'TOML',
  go: 'Go', rust: 'Rust', rs: 'Rust', java: 'Java', kt: 'Kotlin', kotlin: 'Kotlin',
  cs: 'C#', csharp: 'C#', scala: 'Scala', swift: 'Swift', dart: 'Dart', c: 'C', h: 'C',
  cpp: 'C++', 'c++': 'C++', md: 'Markdown', markdown: 'Markdown', diff: 'Diff', patch: 'Diff',
}

export const languageLabel = (lang: string) => {
  const key = lang.trim().toLowerCase()
  return key ? NAMES[key] ?? lang : 'Text'
}

const EXT: Record<string, string> = {
  javascript: 'js', js: 'js', jsx: 'jsx', typescript: 'ts', ts: 'ts', tsx: 'tsx',
  python: 'py', py: 'py', bash: 'sh', sh: 'sh', shell: 'sh', zsh: 'sh', console: 'sh',
  sql: 'sql', postgres: 'sql', json: 'json', css: 'css', scss: 'scss', less: 'less',
  html: 'html', xml: 'xml', svg: 'svg', yaml: 'yml', yml: 'yml', toml: 'toml',
  go: 'go', rust: 'rs', rs: 'rs', java: 'java', kotlin: 'kt', kt: 'kt', csharp: 'cs',
  cs: 'cs', scala: 'scala', swift: 'swift', dart: 'dart', c: 'c', h: 'c', cpp: 'cpp',
  'c++': 'cpp', md: 'md', markdown: 'md', diff: 'diff', patch: 'diff',
}

export const fileExtension = (lang: string) => EXT[lang.trim().toLowerCase()] ?? 'txt'
