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
  return { clock, report, answer }
}

async function band($) {
  const ui = await $.ui.mount({ plugin: 'cc-pr', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false, isCollapsed: false, isWorking: false, rows: 10 } })
  const shown = []
  const walk = (node) => (typeof node === 'string' ? shown.push(node) : node?.children?.forEach(walk))
  walk(await ui.drawn())
  return shown
}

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
