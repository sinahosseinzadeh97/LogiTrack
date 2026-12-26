import { expect, it } from 'vitest'
import { parseCapacity } from './capacity'

it('accepts whole numbers of orders the API can return, and nothing else', () => {
  expect(['1', '100', '500'].map(parseCapacity)).toEqual([1, 100, 500])
  expect(['', '0', '-5', '12.5', '501', 'abc'].map(parseCapacity)).toEqual(Array(6).fill(undefined))
})
