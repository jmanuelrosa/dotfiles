import { expect, mock, test } from 'claude-code/testing'

const ROOT = '/work/app'
const FORCE_PUSH_DENIED = 'Permission to use Bash with command git push --force has been denied.'

// One session on a branch; a command containing DENY is refused by a rule, one containing SANDBOX by the sandbox.
function stubSession(on) {
  mock.store(on)
  mock.clock(on)
  const session = { id: 's1' }
  on('session.id', () => ({ value: session.id }))
  on('session.cwd', () => ({ value: ROOT }))
  on('session.root', () => ({ value: ROOT }))
  on('process.run', () => ({ value: { exitCode: 0, stdout: 'fix/PROJ-1-x\n', stderr: '' } }))
  on('command.register', () => ({ value: undefined }))
  on('session.start', ($, e) => ({ cwd: e.cwd }))
  on('session.end', ($, e) => ({ sessionId: e.sessionId }))
  on('tool.call', ($, e) => {
    const command = String(e.command ?? '')
    if (command.includes('--force')) return { deny: FORCE_PUSH_DENIED }
    if (command.includes('plugins')) return { isError: true, result: 'Exit code 1', text: 'Exit code 1\nmkdir: plugins: Operation not permitted' }
    return { result: { stdout: '', stderr: '' }, text: '' }
  })
  return session
}

const start = ($) => $.session.start({ cwd: ROOT, surface: 'terminal', isInteractive: true })
const bash = ($, command) => $.tool.call({ tool: 'Bash', command })

async function band($) {
  const ui = await $.ui.mount({ plugin: 'cc-steps', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false, isCollapsed: false, isWorking: false, rows: 10 } })
  const shown = []
  const walk = (node) => (typeof node === 'string' ? shown.push(node) : node?.children?.forEach(walk))
  walk(await ui.drawn())
  return shown
}

test('collects refused commands once each and counts them above the prompt', async ($, on) => {
  stubSession(on)
  await start($)
  await bash($, 'pnpm test')
  await bash($, 'git push --force')
  await bash($, 'git push --force')
  await bash($, 'mkdir plugins')
  expect(await band($)).toEqual(['you   ', '2 steps waiting', '/steps'])
})

test('a refused call still returns its own result to the model', async ($, on) => {
  stubSession(on)
  await start($)
  expect(await bash($, 'git push --force')).toMatchObject({ deny: FORCE_PUSH_DENIED })
})

test('/steps lists every session, this one first, as fish commands', async ($, on) => {
  const session = stubSession(on)
  await start($)
  await bash($, 'git push --force')
  session.id = 's2'
  await start($)
  await bash($, 'mkdir plugins')
  const reply = await $.command.run({ command: 'steps', args: '' })
  expect(reply.isTextDisplayOnly).toBe(true)
  expect(reply.text.indexOf('**This session**')).toBe(0)
  expect(reply.text).toContain('```fish\ncd /work/app\nmkdir plugins\n```')
  expect(reply.text).toContain('**app @ fix/PROJ-1-x**')
  expect(reply.text).toContain('git push --force')
})

test('/steps clear empties this session and the band', async ($, on) => {
  stubSession(on)
  await start($)
  await bash($, 'git push --force')
  await $.command.run({ command: 'steps', args: 'clear' })
  expect(await band($)).toEqual([])
  expect((await $.command.run({ command: 'steps', args: '' })).text).toBe('Nothing is waiting on you.')
})
