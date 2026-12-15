/** Small arithmetic expression compiler. No eval, Function constructor or property access. */
export class ExprError extends Error {
  constructor(message: string) { super(message); this.name = 'ExprError' }
}
type Node =
  | { kind: 'number'; value: number }
  | { kind: 'variable'; name: string }
  | { kind: 'unary'; op: '+' | '-'; value: Node }
  | { kind: 'binary'; op: '+' | '-' | '*' | '/' | '%' | '^'; left: Node; right: Node }
  | { kind: 'call'; name: string; args: Node[] }

const FUNCTIONS: Record<string, (...args: number[]) => number> = {
  abs: Math.abs, acos: Math.acos, asin: Math.asin, atan: Math.atan,
  ceil: Math.ceil, cos: Math.cos, exp: Math.exp, floor: Math.floor,
  log: Math.log10, ln: Math.log, max: Math.max, min: Math.min,
  pow: Math.pow, round: Math.round, sin: Math.sin, sqrt: Math.sqrt, tan: Math.tan,
}
const ARITY: Record<string, [number, number]> = {
  abs:[1,1], acos:[1,1], asin:[1,1], atan:[1,1], ceil:[1,1], cos:[1,1],
  exp:[1,1], floor:[1,1], log:[1,1], ln:[1,1], max:[1,8], min:[1,8],
  pow:[2,2], round:[1,1], sin:[1,1], sqrt:[1,1], tan:[1,1],
}
type Token = { type: 'number' | 'name' | 'op' | 'eof'; value: string }
function tokenize(source: string): Token[] {
  if (source.length > 200) throw new ExprError('Expression is too long')
  const out: Token[] = []
  const pattern = /\s*(?:(\d+(?:\.\d*)?|\.\d+)(?:([eE][+-]?\d+))?|([A-Za-z_][A-Za-z0-9_]*)|(\+|-|\*|\/|%|\^|\(|\)|,))/
  let offset = 0
  while (offset < source.length) {
    const remaining = source.slice(offset)
    if (!remaining.trim()) break
    const match = pattern.exec(remaining)
    if (!match) throw new ExprError(`Unexpected token at position ${offset}`)
    const raw = match[0]
    offset += raw.length
    if (match[1]) out.push({ type: 'number', value: match[1] + (match[2] ?? '') })
    else if (match[3]) out.push({ type: 'name', value: match[3].toLowerCase() })
    else if (match[4]) out.push({ type: 'op', value: match[4] })
    if (out.length > 256) throw new ExprError('Expression is too complex')
  }
  out.push({ type: 'eof', value: '' })
  return out
}
export function compile(source: string, variables: string[] = ['x']): (...values: number[]) => number {
  const tokens = tokenize(source)
  const allowed = new Set(variables.map(v => v.toLowerCase()))
  let index = 0
  const peek = () => tokens[index]
  const take = () => tokens[index++]
  const expect = (value: string) => {
    if (take().value !== value) throw new ExprError(`Expected '${value}'`)
  }
  const primary = (): Node => {
    const token = take()
    if (token.type === 'number') {
      const value = Number(token.value)
      if (!Number.isFinite(value)) throw new ExprError('Invalid number')
      return { kind: 'number', value }
    }
    if (token.type === 'op' && (token.value === '+' || token.value === '-')) return { kind: 'unary', op: token.value, value: expression(3) }
    if (token.type === 'op' && token.value === '(') {
      const node = expression(0); expect(')'); return node
    }
    if (token.type === 'name') {
      if (token.value === 'pi') return { kind: 'number', value: Math.PI }
      if (token.value === 'e') return { kind: 'number', value: Math.E }
      if (peek().value === '(') {
        take()
        const args: Node[] = []
        if (peek().value !== ')') {
          args.push(expression(0))
          while (peek().value === ',') { take(); args.push(expression(0)) }
        }
        expect(')')
        const range = ARITY[token.value]
        if (!range) throw new ExprError(`Function '${token.value}' is not allowed`)
        if (args.length < range[0] || args.length > range[1]) throw new ExprError(`Function '${token.value}' expects ${range[0]}–${range[1]} arguments`)
        return { kind: 'call', name: token.value, args }
      }
      if (!allowed.has(token.value)) throw new ExprError(`Unknown variable '${token.value}'`)
      return { kind: 'variable', name: token.value }
    }
    throw new ExprError('Expected a number, variable or parenthesized expression')
  }
  const precedence: Record<string, number> = { '+':1, '-':1, '*':2, '/':2, '%':2, '^':3 }
  const expression = (min: number): Node => {
    let left = primary()
    while (peek().type === 'op' && (precedence[peek().value] ?? -1) >= min) {
      const op = take().value as '+' | '-' | '*' | '/' | '%' | '^'
      const p = precedence[op]
      const right = expression(p + (op === '^' ? 0 : 1))
      left = { kind: 'binary', op, left, right }
    }
    return left
  }
  const ast = expression(0)
  if (peek().type !== 'eof') throw new ExprError(`Unexpected token '${peek().value}'`)
  const evaluate = (node: Node, vars: Record<string, number>): number => {
    switch (node.kind) {
      case 'number': return node.value
      case 'variable': return vars[node.name]
      case 'unary': { const v = evaluate(node.value, vars); return node.op === '-' ? -v : v }
      case 'binary': {
        const a = evaluate(node.left, vars), b = evaluate(node.right, vars)
        switch (node.op) {
          case '+': return a + b
          case '-': return a - b
          case '*': return a * b
          case '/': return a / b
          case '%': return a % b
          case '^': return a ** b
          default: throw new ExprError('Unsupported operator')
        }
      }
      case 'call': return FUNCTIONS[node.name](...node.args.map(arg => evaluate(arg, vars)))
    }
  }
  return (...values: number[]) => {
    const vars = Object.fromEntries(variables.map((name, i) => [name.toLowerCase(), values[i] ?? 0]))
    const result = evaluate(ast, vars)
    return result
  }
}
