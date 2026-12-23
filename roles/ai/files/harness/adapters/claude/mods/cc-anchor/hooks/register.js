import { ago, basename, byAttention, firstLine, slugOf, ticketOf } from './anchor.js'

const PANE = 'board'
const KEY = 'session:'
const GOAL_MAX = 80
const STALE_AFTER_MS = 7 * 24 * 60 * 60 * 1000
// A turn shorter than this was watched, so its end needs no notification.
const NOTIFY_AFTER_BUSY_MS = 30 * 1000
// A question left this long was probably missed, so it is raised again once.
const REMIND_AFTER_MS = 3 * 60 * 1000
// Other sessions write the store without a redraw here, so the open board polls.
const BOARD_REFRESH_MS = 5 * 1000
const HEARTBEAT_MS = 30 * 1000
const BOARD_BRIDGE = 'exec "$HOME/.claude/hooks/anchor-board.sh" "$@"'
const STATUS_LABEL = { waiting: 'needs you', busy: 'working', idle: 'idle' }
// Magenta means "waiting on you" in every mod, so it never shares a colour with a warning.
const STATUS_COLOR = { waiting: 'magenta', busy: 'cyan', idle: undefined }
const NEXT_LABEL = 'next ›'

let busySince
let carried
let boardTimer
let reminder
let presence

function boardBridge($, args, row) {
  return $.process.run(['sh', '-c', BOARD_BRIDGE, 'sh', ...args], {
    timeoutMs: 1000,
    ...(row ? { stdin: JSON.stringify(row) } : {}),
  })
}

function publish($, entry) {
  const open = presence
  if (!open || open.sessionId !== entry?.id) return
  const { project, branch, ticket, goal, next, status, updatedAt } = entry
  open.pending = open.pending.then(() => boardBridge($, ['publish', 'claude', open.id], {
    project, branch, ticket, goal, next, status, activityAt: updatedAt,
  })).catch(() => undefined)
  return open.pending
}

async function closePresence($) {
  const open = presence
  if (!open) return
  presence = undefined
  open.timer.cancel()
  await open.pending
  await boardBridge($, ['remove', 'claude', open.id]).catch(() => undefined)
}

async function save($, entry) {
  const saved = { ...entry, updatedAt: await $.clock.now() }
  await $.store.set(KEY + entry.id, saved)
  $.ui.invalidate('ui.render')
  await publish($, saved)
  return saved
}

async function branchIn($, cwd) {
  const git = await $.process.run(['git', 'branch', '--show-current'], { cwd }).catch(() => undefined)
  return git?.exitCode === 0 ? git.stdout.trim() || undefined : undefined
}

// The entry for this session, created on first sight and kept in step with the checked-out branch.
async function track($) {
  const id = await $.session.id()
  const cwd = await $.session.cwd()
  const branch = await branchIn($, cwd)
  const entry = (await $.store.get(KEY + id)) ?? {
    id,
    cwd,
    project: basename(await $.session.root()),
    status: 'idle',
  }
  const isNew = entry.branch === undefined && entry.goal === undefined && entry.endedAt === undefined
  if (isNew && carried?.cwd === cwd) {
    Object.assign(entry, { goal: carried.goal, goalFrom: carried.goalFrom, next: carried.next })
    carried = undefined
  }
  const isUnchanged = !isNew && entry.branch === branch && entry.endedAt === undefined
  if (isUnchanged) return entry
  entry.branch = branch
  entry.ticket = ticketOf(branch)
  if (!entry.goal || entry.goalFrom === 'branch') {
    entry.goal = slugOf(branch)
    entry.goalFrom = entry.goal ? 'branch' : undefined
  }
  delete entry.endedAt
  return await save($, entry)
}

async function prune($) {
  const now = await $.clock.now()
  for (const key of await $.store.keys()) {
    if (!key.startsWith(KEY)) continue
    const entry = await $.store.get(key)
    if (!entry || now - (entry.endedAt ?? entry.updatedAt ?? 0) > STALE_AFTER_MS) await $.store.delete(key)
  }
}

// A taken name rejects, and a throw would skip the rest of session.start.
function unregistered($, name) {
  return (error) => $.ui.log('cc-anchor: /' + name + ' not registered: ' + error.message)
}

export function register(on) {
  on('session.start', async ($, e, next) => {
    await $.command
      .register({ name: 'anchor', description: 'Set what this session is for', argumentHint: '[goal]', immediate: true })
      .catch(unregistered($, 'anchor'))
    await $.command
      .register({ name: 'next', description: 'Note the next step for this session, or clear it', argumentHint: '[step]', immediate: true })
      .catch(unregistered($, 'next'))
    await $.command
      .register({ name: 'board', description: 'Show every open session and which ones need you', immediate: true })
      .catch(unregistered($, 'board'))
    await prune($).catch(() => undefined)
    await closePresence($)
    const entry = await track($).catch(() => undefined)
    if (entry && e.surface === 'terminal' && e.isInteractive) {
      presence = {
        id: Math.random().toString(36).slice(2),
        sessionId: entry.id,
        pending: Promise.resolve(),
        timer: $.clock.every(HEARTBEAT_MS, async () => {
          const live = await $.store.get(KEY + entry.id)
          if (live && live.endedAt === undefined) await publish($, live)
        }),
      }
      await publish($, entry)
    }
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    if (!e.command && !e.isMeta) {
      try {
        const entry = await track($)
        if (!entry.goal) await save($, { ...entry, goal: firstLine(e.text, GOAL_MAX) || undefined, goalFrom: 'prompt' })
      } catch {
        // The anchor is a convenience: a failure here must never hold the prompt back.
      }
    }
    return next(e)
  }).catch(($, e, next) => next(e))

  on('session.state', async ($, e, next) => {
    reminder?.cancel()
    reminder = undefined
    if (e.status === 'waiting') {
      reminder = $.clock.after(REMIND_AFTER_MS, async () => {
        reminder = undefined
        const entry = await $.store.get(KEY + (await $.session.id()))
        await $.ui.notify('still waiting on you: ' + e.waitingFor, { title: entry?.ticket ?? entry?.project })
      })
    }
    try {
      const now = await $.clock.now()
      const ranFor = busySince === undefined ? 0 : now - busySince
      busySince = e.status === 'busy' ? busySince ?? now : undefined
      const entry = await track($)
      const saved = await save($, { ...entry, status: e.status, waitingFor: e.waitingFor })
      if (e.status !== 'busy' && ranFor >= NOTIFY_AFTER_BUSY_MS) {
        const what = e.status === 'waiting' ? 'needs you: ' + e.waitingFor : 'done: ' + (saved.goal ?? saved.branch ?? saved.project)
        await $.ui.notify(what, { title: saved.ticket ?? saved.project })
      }
    } catch {
      // Status is best effort; the session goes on whatever the store says.
    }
    return next(e)
  })

  on('session.end', async ($, e, next) => {
    if (presence?.sessionId === e.sessionId) await closePresence($)
    try {
      const entry = await $.store.get(KEY + e.sessionId)
      if (entry) {
        if (e.reason === 'clear') carried = entry
        await $.store.set(KEY + e.sessionId, { ...entry, status: 'idle', endedAt: await $.clock.now() })
      }
    } catch {
      // Ending fast matters more than the record; a missed end is pruned once stale.
    }
    return next(e)
  })

  on('command.run', { command: 'anchor' }, async ($, e) => {
    const entry = await track($)
    const goal = firstLine(e.args, GOAL_MAX)
    if (!goal) {
      $.ui.toast(entry.goal ? 'Goal: ' + entry.goal : 'No goal yet: /anchor <goal>')
      return {}
    }
    await save($, { ...entry, goal, goalFrom: 'user' })
    return {}
  }).catch(() => ({ text: 'cc-anchor: /anchor failed; claude --debug shows why' }))

  on('command.run', { command: 'next' }, async ($, e) => {
    const entry = await track($)
    await save($, { ...entry, next: firstLine(e.args, GOAL_MAX) || undefined })
    return {}
  }).catch(() => ({ text: 'cc-anchor: /next failed; claude --debug shows why' }))

  on('command.run', { command: 'board' }, async ($) => {
    if ((await $.ui.panes()).some((pane) => pane.id === PANE)) {
      await $.ui.close({ id: PANE })
      return {}
    }
    await $.ui.open({ id: PANE, title: 'Sessions', closeOnEscape: true })
    boardTimer?.cancel()
    boardTimer = $.clock.every(BOARD_REFRESH_MS, async () => {
      if ((await $.ui.panes()).some((pane) => pane.id === PANE)) return $.ui.invalidate('ui.render')
      boardTimer?.cancel()
      boardTimer = undefined
    })
    return {}
  }).catch(() => ({ text: 'cc-anchor: /board failed; claude --debug shows why' }))

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const entry = await $.store.get(KEY + (await $.session.id()))
    if (!entry || !(entry.ticket || entry.goal || entry.next)) return next(e)
    const { Box, Text } = $.ui.resolve(e)
    const header = []
    if (entry.ticket) header.push(Text({ bold: true, color: 'cyan', children: [entry.ticket] }))
    if (entry.goal) header.push(Text({ wrap: 'truncate-end', children: [entry.goal] }))
    if (!entry.next) header.push(Text({ dimColor: true, children: ['/next <step>'] }))
    const rows = []
    if (header.length > 0) rows.push(Box({ flexDirection: 'row', columnGap: 2, children: header }))
    // The next step is what to act on, so it gets its own row and is never truncated behind the goal.
    if (entry.next) {
      rows.push(
        Box({
          flexDirection: 'row',
          columnGap: 2,
          children: [Text({ dimColor: true, children: [NEXT_LABEL] }), Text({ bold: true, wrap: 'truncate-end', children: [entry.next] })],
        }),
      )
    }
    return Box({ flexDirection: 'column', children: rows })
  })

  on('ui.render', { component: 'Pane' }, async ($, e, next) => {
    if (e.requestId !== PANE) return next(e)
    const { Box, Text } = $.ui.resolve(e)
    const self = await $.session.id()
    const now = await $.clock.now()
    const result = await boardBridge($, ['list']).catch(() => undefined)
    let entries
    if (result?.exitCode === 0) entries = JSON.parse(result.stdout)
    else {
      const keys = (await $.store.keys()).filter((key) => key.startsWith(KEY))
      entries = (await Promise.all(keys.map((key) => $.store.get(key))))
        .filter((entry) => entry && entry.endedAt === undefined)
    }
    entries.sort(byAttention)
    if (entries.length === 0) return Text({ dimColor: true, children: ['No open sessions recorded yet.'] })
    return Box({
      flexDirection: 'column',
      children: entries.map((entry) =>
        Box({
          key: (entry.harness ?? 'claude') + ':' + entry.id,
          flexDirection: 'column',
          children: [
            Box({
              flexDirection: 'row',
              columnGap: 1,
              children: [
                Text({ bold: true, color: STATUS_COLOR[entry.status], dimColor: entry.status === 'idle', children: [STATUS_LABEL[entry.status] ?? entry.status] }),
                Text({ bold: true, children: [entry.ticket ?? entry.project] }),
                Text({ dimColor: true, wrap: 'truncate-end', children: [(entry.harness === 'pi' ? '[Pi] ' : '[Claude] ') + [entry.project, entry.branch].filter(Boolean).join(' @ ') + ((entry.harness === 'claude' && entry.id === presence?.id) || (!entry.harness && entry.id === self) ? ' (this)' : '') + ' · ' + ago(now - (entry.updatedAt ?? now))] }),
              ],
            }),
            Text({ wrap: 'truncate-end', children: ['  ' + (entry.goal ?? '(no goal)') + (entry.next ? '  →  next: ' + entry.next : '')] }),
          ],
        }),
      ),
    })
  })
}
