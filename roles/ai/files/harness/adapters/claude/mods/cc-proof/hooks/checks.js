// Pure helpers, kept apart from register.js so the tests can reach them without the engine.

export const CHECKS = ['test', 'typecheck', 'lint', 'build', 'e2e', 'prepush']

const PACKAGE_MANAGER = '(?:pnpm|npm|yarn|bun)(?: run)?'
const PATTERNS = [
  // e2e first: `pnpm test:e2e` would otherwise read as a unit test run.
  ['e2e', new RegExp('^(?:playwright|cypress)\\b|^' + PACKAGE_MANAGER + ' [\\w:-]*(?:e2e|playwright|smoke)')],
  ['prepush', /^make prepush\b/],
  ['test', new RegExp('^(?:vitest|jest|pytest|rspec|go test|cargo test|mix test|claude plugin test|make test|python3? -m pytest)\\b|^' + PACKAGE_MANAGER + ' test\\b')],
  ['typecheck', new RegExp('^(?:tsc|vue-tsc|mypy|pyright|make typecheck)\\b|^' + PACKAGE_MANAGER + ' [\\w:-]*(?:typecheck|type-check|tsc)\\b')],
  ['lint', new RegExp('^(?:eslint|ruff|biome|shellcheck|markdownlint\\S*|golangci-lint|ansible-lint|prettier --check|make lint\\S*)\\b|^' + PACKAGE_MANAGER + ' [\\w:-]*lint\\b')],
  ['build', new RegExp('^(?:make build|go build|cargo build|vite build|next build)\\b|^' + PACKAGE_MANAGER + ' [\\w:-]*build\\b')],
]

const PASSTHROUGH = new Set(['time', 'env', 'exec', 'npx', 'bunx', 'pnpx', 'uvx', 'command'])
const FLAG_WITH_VALUE = new Set(['--with', '--python', '--from', '--directory', '--project', '-p', '--filter', '-C'])

// The command a segment really runs, past env assignments, wrappers and `uv run`-style launchers.
function head(segment) {
  const words = segment.trim().split(/\s+/)
  let i = 0
  while (i < words.length) {
    const word = words[i]
    if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(word) || PASSTHROUGH.has(word)) i += 1
    else if (['uv', 'poetry', 'pipenv', 'hatch'].includes(word) && words[i + 1] === 'run') {
      i += 2
      while (i < words.length && words[i].startsWith('-')) i += FLAG_WITH_VALUE.has(words[i]) ? 2 : 1
    } else if (['pnpm', 'npm', 'yarn', 'bun'].includes(word) && words[i + 1] === 'exec') i += 2
    else break
  }
  const rest = words.slice(i)
  // `pnpm -s --filter host build` runs the same script as `pnpm build`.
  if (['pnpm', 'npm', 'yarn', 'bun'].includes(rest[0])) {
    let j = 1
    while (j < rest.length && rest[j].startsWith('-')) j += FLAG_WITH_VALUE.has(rest[j]) ? 2 : 1
    return [rest[0], ...rest.slice(j)].join(' ')
  }
  return rest.join(' ')
}

// Every check a shell command runs, in order; a segment that runs none adds none.
export function checksIn(command) {
  const found = []
  for (const segment of (command ?? '').split(/&&|\|\||;|\n|\|/)) {
    const runs = head(segment)
    const match = PATTERNS.find(([, pattern]) => pattern.test(runs))
    if (match && !found.includes(match[0])) found.push(match[0])
  }
  return found
}

// The checks a project defines, from its package.json scripts and Makefile targets.
export function checksDefined({ packageJson, makefile }) {
  const names = []
  try {
    names.push(...Object.keys(JSON.parse(packageJson ?? '{}').scripts ?? {}).map((name) => 'pnpm ' + name))
  } catch {
    // A package.json that does not parse defines nothing we can read.
  }
  for (const line of (makefile ?? '').split('\n')) {
    const target = /^([A-Za-z][\w-]*):(?!=)/.exec(line)?.[1]
    if (target) names.push('make ' + target)
  }
  return CHECKS.filter((check) => names.some((name) => checksIn(name).includes(check)))
}

// Where each check stands against the last edit: passed, failed, stale, or never run.
export function verdict(ledger, expected = []) {
  const editedAt = ledger?.editedAt ?? 0
  const out = { passed: [], failed: [], stale: [], missing: [] }
  for (const check of CHECKS) {
    const run = ledger?.checks?.[check]
    if (!run) {
      if (expected.includes(check)) out.missing.push(check)
    } else if (run.at < editedAt) out.stale.push(check)
    else out[run.ok ? 'passed' : 'failed'].push(check)
  }
  return out
}

const LABEL = { test: 'tests', typecheck: 'types', lint: 'lint', build: 'build', e2e: 'e2e', prepush: 'prepush' }

export function labelOf(check) {
  return LABEL[check] ?? check
}

// One line for the person and the model alike: what failed, what went stale, what never ran, what passed.
export function describeVerdict({ passed, failed, stale, missing }) {
  const parts = [
    ...failed.map((check) => labelOf(check) + ' failed'),
    ...stale.map((check) => labelOf(check) + ' stale (ran before the last edit)'),
    ...missing.map((check) => labelOf(check) + ' not run'),
    ...passed.map((check) => labelOf(check) + ' passed'),
  ]
  return parts.join(', ') || 'no checks ran'
}

export function firstLine(text, max) {
  const line = (text ?? '').split('\n').map((part) => part.trim()).find(Boolean) ?? ''
  return line.length > max ? line.slice(0, max - 1) + '…' : line
}

export function ago(ms) {
  const minutes = Math.floor(ms / 60000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return minutes + 'm ago'
  const hours = Math.floor(minutes / 60)
  return hours < 24 ? hours + 'h ago' : Math.floor(hours / 24) + 'd ago'
}
