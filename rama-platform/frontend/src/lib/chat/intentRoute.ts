/**
 * Intent → capability routing. Classifies the user's prompt into 1–3 likely
 * artifact surfaces so `ui_capabilities` sends a focused catalogue instead
 * of the full list. Ambiguous prompts fall back to the full manifest —
 * routing narrows, never removes safety.
 */
import { uiCapabilities, type UiCapability } from './capabilities'

interface Rule { re: RegExp; ids: string[] }

const RULES: Rule[] = [
  { re: /\b(flow\s?chart|flowchart|diagram|process map|state diagram|sequence diagram|er diagram|org chart|decision tree|mind\s?map|concept map)\b/i, ids: ['mermaid', 'artifact'] },
  { re: /\b(plot|chart|graph|visuali[sz]e|histogram|bar chart|line chart|pie chart|scatter|dashboard|trend|compare .*(sales|data|numbers))\b/i, ids: ['chart@2', 'table', 'artifact'] },
  { re: /\b(equation|solve|integral|derivative|matrix|algebra|latex|formula|theorem|proof)\b/i, ids: ['math', 'math-fence', 'artifact'] },
  { re: /\b(table|spreadsheet|pivot|columns?|rows? of data|csv|dataset)\b/i, ids: ['table', 'artifact'] },
  { re: /\b(code|function|script|regex|sql|python|javascript|typescript|debug|refactor)\b/i, ids: ['ascii', 'artifact'] },
  { re: /\b(callout|warning|note|tip|important|caution)\b/i, ids: ['callout'] },
]

/** Capability ids relevant to this prompt, or the full manifest when
 *  nothing matches confidently (or multiple unrelated intents collide). */
export function routedCapabilities(prompt: string): string[] {
  const all = uiCapabilities()
  const matched = new Set<string>()
  for (const rule of RULES) if (rule.re.test(prompt)) rule.ids.forEach(id => matched.add(id))
  // fewer than 2 distinct rule hits → too ambiguous; send everything
  const hits = RULES.filter(r => r.re.test(prompt)).length
  if (hits < 2 && matched.size <= 2) {
    // still narrow when exactly one strong intent matched
    if (hits === 1 && matched.size > 0) return all.filter(id => matched.has(id) || id === 'artifact')
    return all
  }
  const narrowed = all.filter(id => matched.has(id))
  // never drop the generic artifact escape hatch
  return narrowed.length ? [...new Set([...narrowed, 'artifact'])] : all
}
