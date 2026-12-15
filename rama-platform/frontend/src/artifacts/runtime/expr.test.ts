import { describe, expect, it } from 'vitest'
import { compile, ExprError } from './expr'

describe('safe arithmetic expression compiler', () => {
  it('supports arithmetic, precedence, constants and variables', () => {
    expect(compile('x^2 + y', ['x', 'y'])(3, 4)).toBe(13)
    expect(compile('-2^2 + pi')(0)).toBeCloseTo(Math.PI - 4)
    expect(compile('2 * (x + 1)')(3)).toBe(8)
    expect(compile('x + 1   ')(2)).toBe(3)
  })
  it('supports bounded math functions', () => {
    expect(compile('sqrt(abs(x)) + max(2, 3)')(-16)).toBe(7)
  })
  it('rejects unknown identifiers, functions and code injection', () => {
    expect(() => compile('z + 1', ['x'])).toThrow(ExprError)
    expect(() => compile('window.alert(1)', ['x'])).toThrow(ExprError)
    expect(() => compile('x.constructor', ['x'])).toThrow(ExprError)
    expect(() => compile('import(1)', ['x'])).toThrow(ExprError)
  })
  it('rejects malformed and excessive expressions', () => {
    expect(() => compile('x +', ['x'])).toThrow(ExprError)
    expect(() => compile('x'.repeat(201), ['x'])).toThrow(ExprError)
  })
})
