const PANE = 'prs'
const PANE_COLUMNS = 60
const REFRESH_MS = 30 * 1000
const MINUTE_MS = 60 * 1000
// Every mod's band row opens with a label this wide, so the rows line up.
const LABEL = 'pr'.padEnd('next ›'.length)
// The reporter behind the status line and pi's footer; `show` reads its records and never polls.
const SHOW = 'exec "$HOME/.claude/hooks/herdr-sidebar.sh" show --cwd "$1"'
// Magenta means "waiting on you" in every mod, so it never shares a colour with a warning.
const WAITING_COLOR = 'magenta'
const OWNER_COLOR = { you: WAITING_COLOR, ready: 'green' }
const CHECKS_COLOR = { pass: 'green', fail: 'red', pending: 'yellow' }

let action = ''
let prs = []
let timer

async function refresh($) {
  const run = await $.process.run(['sh', '-c', SHOW, 'sh', await $.session.cwd()])
  if (run.exitCode !== 0) return
  const view = JSON.parse(run.stdout)
  if (typeof view.action !== 'string') return
  const hadRows = prs.length > 0
  const isSameAction = view.action === action
  action = view.action
  prs = Array.isArray(view.prs) ? view.prs : []
  // Rows redraw on every read, because their age moves even when nothing else does.
  if (!isSameAction || hadRows || prs.length > 0) $.ui.invalidate('ui.render')
}

const isOpen = async ($) => (await $.ui.panes()).some((pane) => pane.id === PANE)

function ago(ms) {
  const minutes = Math.floor(ms / MINUTE_MS)
  return minutes < 1 ? 'just now' : minutes + 'm ago'
}

function prRow({ Box, Text, Link }, pr, now) {
  const line = (...children) => Box({ flexDirection: 'row', columnGap: 2, flexWrap: 'wrap', children })
  const dim = (text) => Text({ dimColor: true, children: [text] })
  const rows = [
    line(
      Text({ bold: true, children: [pr.name] }),
      Text({ bold: pr.owner !== 'others', color: OWNER_COLOR[pr.owner], dimColor: pr.owner === 'done', children: [pr.step] }),
    ),
  ]
  if (pr.title) rows.push(Text({ wrap: 'truncate-end', children: [pr.title] }))
  if (pr.open) {
    const checks = pr.checks ? [pr.glyph, ...(pr.failing.length > 0 ? [pr.failing.join(', ')] : [])].join(' ') : 'none'
    rows.push(line(Text({ color: CHECKS_COLOR[pr.checks], children: ['CI ' + checks] }), Text({ children: ['review: ' + pr.review] }), ...(pr.round ? [Text({ children: ['round: ' + pr.round] })] : [])))
    rows.push(line(Text({ children: ['open threads: ' + (pr.threads ?? 'unknown')] }), Text({ children: ['merge: ' + pr.merge] })))
    const place = [pr.draft && 'draft', pr.parent && 'stacked on ' + pr.parent].filter(Boolean)
    if (place.length > 0) rows.push(dim(place.join(', ')))
  }
  rows.push(Link({ href: pr.url, label: 'open' }))
  const age = 'updated ' + ago(now - pr.at * 1000)
  rows.push(pr.stale ? Text({ color: 'yellow', children: [age + ', may be out of date'] }) : dim(age))
  return Box({ key: pr.url, flexDirection: 'column', children: rows })
}

export function register(on) {
  on('session.start', async ($, e, next) => {
    // A taken name rejects, and a throw would skip the rest of session.start.
    await $.command
      .register({ name: 'prs', description: "Show or hide this session's PRs, with CI, review and merge state", immediate: true })
      .catch((error) => $.ui.log('cc-pr: /prs not registered: ' + error.message))
    timer?.cancel()
    action = ''
    prs = []
    // A failed read keeps the last answer; the next tick asks again.
    const tick = () => refresh($).catch(() => undefined)
    timer = $.clock.every(REFRESH_MS, tick)
    await tick()
    return next(e)
  })

  on('command.run', { command: 'prs' }, async ($) => {
    if (await isOpen($)) {
      await $.ui.close({ id: PANE })
      return {}
    }
    await refresh($).catch(() => undefined)
    await $.ui.open({ id: PANE, title: 'PRs', closeOnEscape: true, columns: PANE_COLUMNS })
    return {}
  }).catch(() => ({ text: 'cc-pr: /prs failed; claude --debug shows why' }))

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (!action) return next(e)
    const { Box, Text } = $.ui.resolve(e)
    return Box({
      flexDirection: 'row',
      columnGap: 2,
      children: [Text({ dimColor: true, children: [LABEL] }), Text({ color: WAITING_COLOR, wrap: 'truncate-end', children: [action] })],
    })
  })

  on('ui.render', { component: 'Pane' }, async ($, e, next) => {
    if (e.requestId !== PANE) return next(e)
    const elements = $.ui.resolve(e)
    if (prs.length === 0) {
      return elements.Text({ dimColor: true, children: ["No PRs recorded for this session's branch or ticket. They are read only inside herdr."] })
    }
    const now = await $.clock.now()
    return elements.Box({ flexDirection: 'column', rowGap: 1, children: prs.map((pr) => prRow(elements, pr, now)) })
  })
}
