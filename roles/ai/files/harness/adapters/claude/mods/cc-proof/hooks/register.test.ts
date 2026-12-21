import { expect, mock, test } from 'claude-code/testing'

const ROOT = '/work/app'
const SCRIPTS = { test: 'vitest', 'test:e2e': 'playwright test', build: 'vite build', dev: 'vite' }

// One session in a project whose package.json defines test, e2e and build; a command containing FAIL exits non-zero.
function stubSession(on, { answer = 'Stop' } = {}) {
  mock.store(on)
  const clock = mock.clock(on)
  const asked = []
  on('session.id', () => ({ value: 's1' }))
  on('session.cwd', () => ({ value: ROOT }))
  on('session.root', () => ({ value: ROOT }))
  on('fs.read', ($, e) => (String(e.path).endsWith('/package.json') ? { value: JSON.stringify({ scripts: SCRIPTS }) } : { deny: 'ENOENT' }))
  on('command.register', () => ({ value: undefined }))
  on('ui.log', () => ({ value: undefined }))
  on('session.start', ($, e) => ({ cwd: e.cwd }))
  on('prompt.submit', ($, e) => ({ text: e.text, context: e.context }))
  on('tool.call', ($, e) => {
    // $.ui.ask is an AskUserQuestion call through the hooks, so the person's answer is stubbed here.
    if (e.tool === 'AskUserQuestion') {
      asked.push(e)
      return { result: { questions: e.questions, answers: { [e.questions[0].question]: answer } }, text: answer }
    }
    return String(e.command ?? '').includes('FAIL')
      ? { isError: true, result: 'Exit code 1', text: 'Exit code 1' }
      : { result: { stdout: '', stderr: '' }, text: '' }
  })
  return { clock, asked }
}

const start = ($) => $.session.start({ cwd: ROOT, surface: 'terminal', isInteractive: true })
const bash = ($, command) => $.tool.call({ tool: 'Bash', command })
const editFile = ($, path = ROOT + '/src/host.ts') => $.tool.call({ tool: 'Edit', file_path: path, old_string: 'a', new_string: 'b' })
const deliver = ($) => $.prompt.submit({ text: '/deliver', command: { name: 'deliver', args: '' } })

async function band($) {
  const ui = await $.ui.mount({ plugin: 'cc-proof', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false, isCollapsed: false, isWorking: false, rows: 10 } })
  const shown = []
  const walk = (node) => (typeof node === 'string' ? shown.push(node) : node?.children?.forEach(walk))
  walk(await ui.drawn())
  return shown
}

test('records what passed and failed, and what the project defines but never ran', async ($, on) => {
  const { clock } = stubSession(on)
  await start($)
  await editFile($)
  await clock.advance(1000)
  await bash($, 'pnpm test')
  await bash($, 'pnpm build FAIL')
  expect(await band($)).toEqual(['proof ', '✗ build', 'not run: e2e', '✓ tests'])
})

test('an edit after a check makes it stale; an edit outside the project does not', async ($, on) => {
  const { clock } = stubSession(on)
  await start($)
  await bash($, 'pnpm test')
  await clock.advance(1000)
  await editFile($, '/Users/me/notes/plan.md')
  expect(await band($)).toEqual(['proof ', 'not run: build, e2e', '✓ tests'])
  await editFile($)
  expect(await band($)).toEqual(['proof ', 'stale: tests', 'not run: build, e2e'])
})

test('a background run proves nothing yet', async ($, on) => {
  stubSession(on)
  await start($)
  await editFile($)
  await $.tool.call({ tool: 'Bash', command: 'pnpm test', run_in_background: true })
  expect(await band($)).toEqual(['proof ', 'not run: tests, build, e2e'])
})

test('/deliver asks when a check failed, and Stop drops it', async ($, on) => {
  const { clock, asked } = stubSession(on, { answer: 'Stop' })
  await start($)
  await editFile($)
  await clock.advance(1000)
  await bash($, 'pnpm test && pnpm build && pnpm test:e2e FAIL')
  const result = await deliver($)
  expect(asked).toHaveLength(1)
  expect(result).toMatchObject({ drop: expect.stringContaining('tests failed') })
})

test('/deliver goes on with the ledger attached when the person ships anyway', async ($, on) => {
  const { clock } = stubSession(on, { answer: 'Ship anyway' })
  await start($)
  await editFile($)
  await clock.advance(1000)
  await bash($, 'pnpm test')
  const result = await deliver($)
  expect(result.drop).toBe(undefined)
  expect(result.context?.[0]).toContain('build not run, e2e not run, tests passed')
})

test('/deliver does not ask when every check passed after the last edit', async ($, on) => {
  const { clock, asked } = stubSession(on)
  await start($)
  await editFile($)
  await clock.advance(1000)
  await bash($, 'pnpm build && pnpm test && npx playwright test')
  const result = await deliver($)
  expect(asked).toHaveLength(0)
  expect(result.context?.[0]).toContain('tests passed, build passed, e2e passed')
})

test('/proof prints the ledger for a PR body', async ($, on) => {
  const { clock } = stubSession(on)
  await start($)
  await editFile($)
  await clock.advance(1000)
  await bash($, 'pnpm test')
  const reply = await $.command.run({ command: 'proof', args: '' })
  expect(reply.text).toContain('- tests: passed, `pnpm test` just now')
  expect(reply.text).toContain('- e2e: not run')
})
