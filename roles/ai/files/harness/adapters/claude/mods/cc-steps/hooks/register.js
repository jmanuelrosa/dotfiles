import { basename, forFish, stepOf } from './steps.js'

const KEY = 'session:'
const STALE_AFTER_MS = 7 * 24 * 60 * 60 * 1000
// Every mod's band row opens with a label this wide, so cc-anchor, cc-proof and cc-steps line up.
const LABEL_WIDTH = 'next ›'.length
const LABEL = 'you'.padEnd(LABEL_WIDTH)

async function recordOf($) {
  const id = await $.session.id()
  const saved = await $.store.get(KEY + id)
  if (saved) return saved
  const cwd = await $.session.cwd()
  const git = await $.process.run(['git', 'branch', '--show-current'], { cwd }).catch(() => undefined)
  return { id, cwd, project: basename(await $.session.root()), branch: git?.exitCode === 0 ? git.stdout.trim() || undefined : undefined, steps: [] }
}

async function save($, record) {
  await $.store.set(KEY + record.id, { ...record, updatedAt: await $.clock.now() })
  $.ui.invalidate('ui.render')
}

async function note($, tool, e, result) {
  const step = stepOf(tool, e, result)
  if (!step) return
  const record = await recordOf($)
  const isKnown = record.steps.some((known) => known.command === step.command && known.edit === step.edit)
  if (!isKnown) await save($, { ...record, steps: [...record.steps, { ...step, at: await $.clock.now() }] })
}

function render(record, self) {
  const title = (record.id === self ? 'This session' : record.project + (record.branch ? ' @ ' + record.branch : '')) + (record.endedAt ? ' (closed)' : '')
  const lines = ['**' + title + '**, in `' + record.cwd + '`', '']
  const commands = record.steps.filter((step) => step.command)
  if (commands.length > 0) {
    lines.push('```fish', 'cd ' + record.cwd, ...commands.map((step) => forFish(step.command)), '```')
    lines.push(...commands.map((step) => '- `' + step.command.split('\n')[0] + '`: ' + step.kind + ', ' + step.why))
  }
  lines.push(...record.steps.filter((step) => step.edit).map((step) => '- edit `' + step.edit + '` yourself: ' + step.kind + ', ' + step.why))
  return lines.join('\n')
}

export function register(on) {
  on('session.start', async ($, e, next) => {
    await $.command
      .register({ name: 'steps', description: 'List the steps the sandbox or a rule left for you; "clear" empties this session\'s', argumentHint: '[clear]' })
      .catch((error) => $.ui.log('cc-steps: /steps not registered: ' + error.message))
    try {
      const now = await $.clock.now()
      for (const key of await $.store.keys()) {
        const record = await $.store.get(key)
        if (!record || record.steps?.length === 0 || now - (record.updatedAt ?? 0) > STALE_AFTER_MS) await $.store.delete(key)
      }
    } catch {
      // Pruning is housekeeping; a failure leaves old steps listed, nothing worse.
    }
    return next(e)
  })

  on('tool.call', { tool: ['Bash', 'Edit', 'Write', 'MultiEdit', 'NotebookEdit'] }, async ($, e, next) => {
    const result = await next(e)
    try {
      await note($, e.tool, e, result)
    } catch {
      // Observing only: the call's own result goes back untouched.
    }
    return result
    // Only a throw from next itself lands here: the body above swallows its own.
  }).catch(($, e, next) => next(e))

  on('session.end', async ($, e, next) => {
    try {
      const record = await $.store.get(KEY + e.sessionId)
      if (record) await $.store.set(KEY + e.sessionId, { ...record, endedAt: await $.clock.now() })
    } catch {
      // A missed close only drops the "(closed)" mark.
    }
    return next(e)
  })

  on('command.run', { command: 'steps' }, async ($, e) => {
    const self = await $.session.id()
    if (e.args.trim() === 'clear') {
      await $.store.delete(KEY + self)
      $.ui.invalidate('ui.render')
      return { text: 'Cleared the steps this session left for you.', isTextDisplayOnly: true }
    }
    const records = (await Promise.all((await $.store.keys()).map((key) => $.store.get(key))))
      .filter((record) => record?.steps?.length > 0)
      .sort((a, b) => (a.id === self ? -1 : b.id === self ? 1 : (b.updatedAt ?? 0) - (a.updatedAt ?? 0)))
    if (records.length === 0) return { text: 'Nothing is waiting on you.', isTextDisplayOnly: true }
    return { text: records.map((record) => render(record, self)).join('\n\n'), isTextDisplayOnly: true }
  }).catch(() => ({ text: 'cc-steps: /steps failed; claude --debug shows why', isTextDisplayOnly: true }))

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const record = await $.store.get(KEY + (await $.session.id()))
    const count = record?.steps?.length ?? 0
    if (count === 0) return next(e)
    const { Box, Text } = $.ui.resolve(e)
    // Magenta means "waiting on you" in every mod, so it never shares a colour with a warning.
    return Box({
      flexDirection: 'row',
      columnGap: 2,
      children: [
        Text({ dimColor: true, children: [LABEL] }),
        Text({ color: 'magenta', children: [count + (count === 1 ? ' step' : ' steps') + ' waiting'] }),
        Text({ dimColor: true, children: ['/steps'] }),
      ],
    })
  })
}
