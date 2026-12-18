import { expect, test } from 'claude-code/testing'
import { checksDefined, checksIn, describeVerdict, verdict } from './checks.js'

test('finds the checks a shell command runs', () => {
  expect(checksIn('pnpm test')).toEqual(['test'])
  expect(checksIn('pnpm test:e2e')).toEqual(['e2e'])
  expect(checksIn('cd app && pnpm -s tsc --noEmit -p . 2>&1 | tail -20')).toEqual(['typecheck'])
  expect(checksIn('PYTHONDONTWRITEBYTECODE=1 uv run --no-project --with pytest python -m pytest roles -q')).toEqual(['test'])
  expect(checksIn('pnpm --filter host build && pnpm lint')).toEqual(['build', 'lint'])
  expect(checksIn('make lint-static')).toEqual(['lint'])
  expect(checksIn('npx playwright test')).toEqual(['e2e'])
})

test('ignores commands that only mention a check', () => {
  expect(checksIn('rg -n lint src')).toEqual([])
  expect(checksIn('git push')).toEqual([])
  expect(checksIn('cat package.json | jq .scripts.test')).toEqual([])
})

test("reads the checks a project defines from package.json and the Makefile", () => {
  const packageJson = JSON.stringify({ scripts: { test: 'vitest', 'test:e2e': 'playwright test', dev: 'vite' } })
  expect(checksDefined({ packageJson, makefile: 'lint: ## lint\nVAR := 1\nprepush:\n' })).toEqual(['test', 'lint', 'e2e', 'prepush'])
  expect(checksDefined({ packageJson: 'not json' })).toEqual([])
})

test('judges each check against the last edit', () => {
  const ledger = { editedAt: 10, checks: { test: { ok: true, at: 12 }, build: { ok: false, at: 11 }, lint: { ok: true, at: 5 } } }
  const result = verdict(ledger, ['e2e', 'test'])
  expect(result).toEqual({ passed: ['test'], failed: ['build'], stale: ['lint'], missing: ['e2e'] })
  expect(describeVerdict(result)).toBe('build failed, lint stale (ran before the last edit), e2e not run, tests passed')
})
