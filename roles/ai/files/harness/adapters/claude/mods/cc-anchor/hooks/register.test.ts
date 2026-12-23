import { expect, mock, test } from 'claude-code/testing'

const SESSION = 's1'
const CWD = '/work/app'
const BRANCH = 'fix/PROJ-12-login-loop'

// The engine stand-ins every test needs: one session on a ticket branch, with a store and a clock.
function stubSession(on, { branch = BRANCH, rows } = {}) {
  const session = { id: SESSION }
  mock.store(on)
  const clock = mock.clock(on)
  const notified = []
  on('session.id', () => ({ value: session.id }))
  on('session.cwd', () => ({ value: CWD }))
  on('session.root', () => ({ value: CWD }))
  const calls = []
  on('process.run', (_$, e) => {
    calls.push(e)
    if (e.argv.includes('list')) return { value: { exitCode: rows ? 0 : 127, stdout: JSON.stringify(rows ?? []), stderr: '' } }
    return { value: { exitCode: 0, stdout: branch + '\n', stderr: '' } }
  })
  on('command.register', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('ui.log', () => ({ value: undefined }))
  on('ui.notify', ($, e) => {
    notified.push(e)
    return { value: { isSent: true, channel: 'terminal' } }
  })
  on('session.start', ($, e) => ({ cwd: e.cwd }))
  on('session.state', ($, e) => ({ status: e.status }))
  on('prompt.submit', ($, e) => ({ text: e.text }))
  on('session.end', ($, e) => ({ sessionId: e.sessionId }))
  return { clock, notified, session, calls }
}

// The band's text, in drawing order.
async function band($) {
  const ui = await $.ui.mount({ plugin: 'cc-anchor', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false, isCollapsed: false, isWorking: false, rows: 10 } })
  const shown = []
  const walk = (node) => (typeof node === 'string' ? shown.push(node) : node?.children?.forEach(walk))
  walk(await ui.drawn())
  return shown
}

const start = ($) => $.session.start({ cwd: CWD, surface: 'terminal', isInteractive: true })


test('anchors a new session to its branch ticket and slug', async ($, on) => {
  stubSession(on)
  await start($)
  expect(await band($)).toEqual(['PROJ-12', 'login loop', '/next <step>'])
})

test('/anchor and /next update the band', async ($, on) => {
  stubSession(on)
  await start($)
  await $.command.run({ command: 'anchor', args: 'stop the login redirect loop' })
  await $.command.run({ command: 'next', args: 'add a regression test' })
  expect(await band($)).toEqual(['PROJ-12', 'stop the login redirect loop', 'next ›', 'add a regression test'])
  await $.command.run({ command: 'next', args: '' })
  expect(await band($)).toEqual(['PROJ-12', 'stop the login redirect loop', '/next <step>'])
})

test('on a branch with no slug the first prompt becomes the goal', async ($, on) => {
  stubSession(on, { branch: 'main' })
  await start($)
  await $.prompt.submit({ text: 'why does the board flicker?\nsome detail' })
  await $.prompt.submit({ text: 'a later prompt' })
  expect(await band($)).toEqual(['why does the board flicker?', '/next <step>'])
})

test('notifies with the ticket when a long turn ends, not a short one', async ($, on) => {
  const { clock, notified } = stubSession(on)
  await start($)
  await $.session.state({ status: 'busy' })
  await clock.advance(5 * 1000)
  await $.session.state({ status: 'idle' })
  expect(notified).toHaveLength(0)
  await $.session.state({ status: 'busy' })
  await clock.advance(45 * 1000)
  await $.session.state({ status: 'waiting', waitingFor: 'permission prompt' })
  expect(notified).toHaveLength(1)
  expect(notified[0]).toMatchObject({ text: 'needs you: permission prompt', title: 'PROJ-12' })
})

test('reminds once when a question waits three minutes, and not when it was answered', async ($, on) => {
  const { clock, notified } = stubSession(on)
  await start($)
  await $.session.state({ status: 'waiting', waitingFor: 'input needed' })
  await clock.advance(60 * 1000)
  await $.session.state({ status: 'idle' })
  await clock.advance(5 * 60 * 1000)
  await clock.settle()
  expect(notified).toHaveLength(0)
  await $.session.state({ status: 'waiting', waitingFor: 'input needed' })
  await clock.advance(3 * 60 * 1000)
  await clock.settle()
  expect(notified).toHaveLength(1)
  expect(notified[0]).toMatchObject({ text: 'still waiting on you: input needed', title: 'PROJ-12' })
  await clock.advance(10 * 60 * 1000)
  await clock.settle()
  expect(notified).toHaveLength(1)
})

// The board's text, one string per drawn Text, in drawing order.
async function board($) {
  const ui = await $.ui.mount({ plugin: 'cc-anchor', surface: 'terminal', component: 'Pane', requestId: 'board', props: {} })
  const shown = []
  const walk = (node) => (typeof node === 'string' ? shown.push(node) : node?.children?.forEach(walk))
  walk(await ui.drawn())
  return shown
}

test('the board lists open sessions, the one that needs you first', async ($, on) => {
  const { session } = stubSession(on)
  await start($)
  await $.session.state({ status: 'busy' })
  session.id = 's2'
  await start($)
  await $.command.run({ command: 'anchor', args: 'review the payments PR' })
  await $.session.state({ status: 'busy' })
  await $.session.state({ status: 'waiting', waitingFor: 'permission prompt' })
  session.id = 's3'
  await start($)
  await $.session.end({ reason: 'prompt_input_exit', sessionId: 's3', resume: { id: 's3' } })
  const shown = await board($)
  expect(shown[0]).toBe('needs you')
  expect(shown).toContain('  review the payments PR')
  expect(shown.filter((text) => text === 'working')).toHaveLength(1)
  expect(shown.join(' ')).not.toContain('s3')
  expect(shown.filter((text) => /\(this\)/.test(text))).toHaveLength(0)
})

test('the live row follows note changes and is removed on exit', async ($, on) => {
  const { calls } = stubSession(on)
  await start($)
  await $.command.run({ command: 'next', args: 'write the regression test' })
  await $.session.end({ reason: 'prompt_input_exit', sessionId: SESSION, resume: { id: SESSION } })
  const writes = calls.filter((call) => call.argv.includes('publish'))
  expect(writes.length).toBe(2)
  expect(writes[1].argv).not.toContain('write the regression test')
  expect(JSON.stringify(writes[1])).toContain('write the regression test')
  expect(calls.at(-1).argv.slice(-3)).toEqual(['remove', 'claude', writes[1].argv.at(-1)])
})

test('the board includes a Pi session from the shared registry', async ($, on) => {
  stubSession(on, { rows: [{ id: 'pi-live', harness: 'pi', status: 'busy', project: 'dotfiles', goal: 'Port the mod', next: 'Write the test' }] })
  await start($)
  const shown = await board($)
  expect(shown).toContain('  Port the mod  →  next: Write the test')
  expect(shown.join(' ')).toContain('[Pi]')
})

test('/clear carries the anchor over to the session that follows', async ($, on) => {
  const { session } = stubSession(on, { branch: 'main' })
  await start($)
  await $.command.run({ command: 'anchor', args: 'migrate the cron jobs' })
  await $.command.run({ command: 'next', args: 'dry-run staging' })
  await $.session.end({ reason: 'clear', sessionId: SESSION, resume: { id: SESSION } })
  session.id = 's1-after-clear'
  await $.prompt.submit({ text: 'continue' })
  expect(await band($)).toEqual(['migrate the cron jobs', 'next ›', 'dry-run staging'])
})
