import { expect, mock, test } from 'claude-code/testing'

const CWD = '/work/app'
const TICK_MS = 30 * 1000

// A session whose reporter answers with whatever `report` holds at the time.
function stubSession(on) {
  const clock = mock.clock(on)
  const report = { exitCode: 0, stdout: JSON.stringify({ ticket: '', pr: '', action: '' }), stderr: '' }
  on('session.cwd', () => ({ value: CWD }))
  on('session.start', ($, e) => ({ cwd: e.cwd }))
  on('process.run', () => ({ value: { ...report } }))
  const answer = (action) => Object.assign(report, { exitCode: 0, stdout: JSON.stringify({ ticket: '', pr: '', action }) })
  const open = new Set()
  on('ui.panes', () => ({ value: [...open].map((id) => ({ id })) }))
  on('ui.open', ($, e) => {
    open.add(e.id)
    return { value: { isPlaced: true } }
  })
  on('ui.close', ($, e) => {
    open.delete(e.id)
    return { value: undefined }
  })
  return { clock, report, answer, open }
}

async function drawn($, site) {
  const ui = await $.ui.mount({ plugin: 'cc-pr', surface: 'terminal', ...site })
  const shown = []
  const walk = (node) => (typeof node === 'string' ? shown.push(node) : node?.children?.forEach(walk))
  walk(await ui.drawn())
  return { ui, shown }
}

const band = async ($) =>
  (await drawn($, { component: 'AbovePrompt', props: { hasSurvey: false, isCollapsed: false, isWorking: false, rows: 10 } })).shown

const pane = ($) => drawn($, { component: 'Pane', requestId: 'prs', props: {} })

const start = ($) => $.session.start({ cwd: CWD, surface: 'terminal', isInteractive: true })

test('stays hidden until a PR waits on you, then follows it while the session is idle', async ($, on) => {
  const { clock, answer } = stubSession(on)
  await start($)
  expect(await band($)).toEqual([])
  answer('api#31 checks failed')
  await clock.advance(TICK_MS)
  await clock.settle()
  expect(await band($)).toEqual(['pr    ', 'api#31 checks failed'])
  answer('')
  await clock.advance(TICK_MS)
  await clock.settle()
  expect(await band($)).toEqual([])
})

test('a reporter that fails keeps the last answer', async ($, on) => {
  const { clock, report, answer } = stubSession(on)
  answer('#7 changes requested')
  await start($)
  Object.assign(report, { exitCode: 1, stdout: '' })
  await clock.advance(TICK_MS)
  await clock.settle()
  expect(await band($)).toEqual(['pr    ', '#7 changes requested'])
})

const PR = {
  name: 'acme-api#31', url: 'https://github.com/acme/acme-api/pull/31', title: 'Add the cart', open: true, owner: 'you', step: 'fix CI',
  checks: 'fail', glyph: '✗', failing: ['lint', 'e2e'], review: 'approved', round: 'R2 fixed', threads: 3, merge: 'blocked',
  draft: false, parent: '#30', at: 0, stale: false,
}

test('/prs opens the pane and closes it again', async ($, on) => {
  const { open } = stubSession(on)
  await start($)
  await $.command.run({ command: 'prs', args: '' })
  expect([...open]).toEqual(['prs'])
  await $.command.run({ command: 'prs', args: '' })
  expect([...open]).toEqual([])
})

test('the pane shows each PR with its next step, state and link', async ($, on) => {
  const { report } = stubSession(on)
  report.stdout = JSON.stringify({ ticket: '', pr: '', action: '', prs: [PR] })
  await start($)
  const { ui, shown } = await pane($)
  for (const text of ['acme-api#31', 'fix CI', 'Add the cart', 'CI ✗ lint, e2e', 'review: approved', 'round: R2 fixed', 'open threads: 3', 'merge: blocked', 'stacked on #30']) {
    expect(shown).toContain(text)
  }
  expect((await ui.find({ type: 'Link' })).props.href).toBe(PR.url)
})

test('an old reading and an unread thread count say so', async ($, on) => {
  const { report } = stubSession(on)
  report.stdout = JSON.stringify({ ticket: '', pr: '', action: '', prs: [{ ...PR, threads: null, stale: true }] })
  await start($)
  const { shown } = await pane($)
  expect(shown).toContain('open threads: unknown')
  expect(shown.join(' ')).toContain('may be out of date')
})

test('the pane says why it is empty', async ($, on) => {
  stubSession(on)
  await start($)
  expect((await pane($)).shown.join(' ')).toContain('only inside herdr')
})
