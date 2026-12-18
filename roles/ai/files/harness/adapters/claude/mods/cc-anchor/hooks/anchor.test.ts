import { expect, test } from 'claude-code/testing'
import { ago, byAttention, firstLine, slugOf, ticketOf } from './anchor.js'

test('reads the ticket from a Jira or GitHub branch', () => {
  expect(ticketOf('fix/PROJ-123-login-loop')).toBe('PROJ-123')
  expect(ticketOf('feature/gh-456-dark-mode')).toBe('gh-456')
  expect(ticketOf('chore/bump-deps')).toBe(undefined)
  expect(ticketOf('main')).toBe(undefined)
})

test('turns the branch slug into a goal', () => {
  expect(slugOf('fix/PROJ-123-login-loop')).toBe('login loop')
  expect(slugOf('chore/bump-deps')).toBe('bump deps')
  expect(slugOf('fix/PROJ-123')).toBe(undefined)
  expect(slugOf('main')).toBe(undefined)
})

test('keeps the first non-empty line, cut to the limit', () => {
  expect(firstLine('\n  review the board pane\nmore', 80)).toBe('review the board pane')
  expect(firstLine('abcdef', 4)).toBe('abc…')
  expect(firstLine(undefined, 4)).toBe('')
})

test('orders sessions by what needs the person first', () => {
  const sorted = [
    { id: 'a', status: 'idle', updatedAt: 3 },
    { id: 'b', status: 'busy', updatedAt: 1 },
    { id: 'c', status: 'waiting', updatedAt: 1 },
    { id: 'd', status: 'idle', updatedAt: 5 },
  ].sort(byAttention)
  expect(sorted.map((entry) => entry.id)).toEqual(['c', 'b', 'd', 'a'])
})

test('says how long ago', () => {
  expect(ago(30 * 1000)).toBe('just now')
  expect(ago(5 * 60 * 1000)).toBe('5m ago')
  expect(ago(3 * 60 * 60 * 1000)).toBe('3h ago')
  expect(ago(2 * 24 * 60 * 60 * 1000)).toBe('2d ago')
})
