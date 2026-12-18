import { expect, test } from 'claude-code/testing'
import { forFish, stepOf } from './steps.js'

test('a rule or classifier denial is a step; the person declining is not', () => {
  expect(stepOf('Bash', { command: 'git push --force' }, { deny: 'Permission to use Bash with command git push --force has been denied.' })).toEqual({
    kind: 'denied',
    command: 'git push --force',
    why: 'Permission to use Bash with command git push --force has been denied.',
  })
  expect(stepOf('Bash', { command: 'rm x' }, { deny: "The user doesn't want to proceed with this tool use." })).toBe(undefined)
})

test('a sandbox refusal is a step; an ordinary failure is not', () => {
  const sandboxed = { isError: true, text: 'Exit code 1\nmkdir: /Users/me/.claude/plugins/x: Operation not permitted' }
  expect(stepOf('Bash', { command: 'mkdir ~/.claude/plugins/x' }, sandboxed)).toMatchObject({ kind: 'sandbox', why: 'mkdir: /Users/me/.claude/plugins/x: Operation not permitted' })
  expect(stepOf('Bash', { command: 'pnpm test' }, { isError: true, text: 'Exit code 1\n3 failed' })).toBe(undefined)
  expect(stepOf('Bash', { command: 'ls' }, { result: { stdout: '', stderr: '' }, text: '' })).toBe(undefined)
})

test('a denied edit is a step naming the file', () => {
  expect(stepOf('Edit', { file_path: '/repo/settings.json' }, { deny: 'denied by a rule' })).toEqual({ kind: 'denied', edit: '/repo/settings.json', why: 'denied by a rule' })
})

test('commands a fish prompt reads differently run through bash -c', () => {
  expect(forFish('git branch -D feature/x')).toBe('git branch -D feature/x')
  expect(forFish('make check && make run')).toBe('make check && make run')
  expect(forFish('export FOO=1')).toBe("bash -c 'export FOO=1'")
  expect(forFish("echo $(git rev-parse HEAD) 'x'")).toBe("bash -c 'echo $(git rev-parse HEAD) \\'x\\''")
})
