import { CHECKS, ago, checksDefined, checksIn, describeVerdict, firstLine, labelOf, verdict } from './checks.js'

const KEY = 'session:'
// The skills that ship a branch; each is held when the ledger has doubts.
const SHIP_COMMANDS = ['deliver', 'pr']
const SHIP_ANYWAY = 'Ship anyway'
const COMMAND_MAX = 120
const STALE_AFTER_MS = 7 * 24 * 60 * 60 * 1000
// Every mod's band row opens with a label this wide, so cc-anchor, cc-proof and cc-steps line up.
const LABEL_WIDTH = 'next ›'.length
const LABEL = 'proof'.padEnd(LABEL_WIDTH)

let carried

async function ledgerOf($) {
  const id = await $.session.id()
  const saved = await $.store.get(KEY + id)
  if (saved) return saved
  const cwd = await $.session.cwd()
  // After /clear the code on disk is what it was, so the checks still speak for it.
  if (carried?.cwd === cwd) return { ...carried, id }
  return { id, cwd, checks: {} }
}

async function save($, ledger) {
  await $.store.set(KEY + ledger.id, { ...ledger, updatedAt: await $.clock.now() })
  $.ui.invalidate('ui.render')
}

async function definedChecks($) {
  const root = await $.session.root()
  const packageJson = await $.fs.read(root + '/package.json').catch(() => undefined)
  const makefile = await $.fs.read(root + '/Makefile').catch(() => undefined)
  return checksDefined({ packageJson, makefile })
}

async function prune($) {
  const now = await $.clock.now()
  for (const key of await $.store.keys()) {
    const ledger = await $.store.get(key)
    if (!ledger || now - (ledger.updatedAt ?? 0) > STALE_AFTER_MS) await $.store.delete(key)
  }
}

export function register(on) {
  on('session.start', async ($, e, next) => {
    await $.command
      .register({ name: 'proof', description: 'Show which checks ran since the last edit, ready for a PR body' })
      .catch((error) => $.ui.log('cc-proof: /proof not registered: ' + error.message))
    await prune($).catch(() => undefined)
    try {
      await save($, { ...(await ledgerOf($)), expected: await definedChecks($) })
    } catch {
      // Without the project's own checks the ledger still records what runs.
    }
    return next(e)
  })

  on('tool.call', { tool: 'Bash' }, async ($, e, next) => {
    const result = await next(e)
    try {
      const found = checksIn(e.command)
      // A background run answers before it finishes, so its result proves nothing yet.
      if (found.length > 0 && !result.deny && !e.run_in_background) {
        const ledger = await ledgerOf($)
        const at = await $.clock.now()
        const run = { ok: !result.isError, at, command: firstLine(e.command, COMMAND_MAX) }
        await save($, { ...ledger, checks: { ...ledger.checks, ...Object.fromEntries(found.map((check) => [check, run])) } })
      }
    } catch {
      // The ledger observes; the call's own result goes back untouched whatever happens here.
    }
    return result
    // Only a throw from next itself lands here: the body above swallows its own.
  }).catch(($, e, next) => next(e))

  on('tool.call', { tool: ['Edit', 'Write', 'MultiEdit', 'NotebookEdit'] }, async ($, e, next) => {
    const result = await next(e)
    try {
      const root = await $.session.root()
      const path = e.file_path ?? e.notebook_path ?? ''
      // Plans, memory and scratch files outside the project change no code the checks cover.
      if (!result.deny && !result.isError && path.startsWith(root + '/')) {
        await save($, { ...(await ledgerOf($)), editedAt: await $.clock.now() })
      }
    } catch {
      // As above: never disturb the edit's own result.
    }
    return result
  }).catch(($, e, next) => next(e))

  on('prompt.submit', async ($, e, next) => {
    if (!SHIP_COMMANDS.includes(e.command?.name)) return next(e)
    const ledger = await ledgerOf($)
    const summary = describeVerdict(verdict(ledger, ledger.expected))
    const { failed, stale, missing } = verdict(ledger, ledger.expected)
    const isDoubtful = ledger.editedAt !== undefined && failed.length + stale.length + missing.length > 0
    if (isDoubtful) {
      const answer = await $.ui
        .ask('Since the last edit: ' + summary + '. Ship anyway?', { header: 'cc-proof', options: [SHIP_ANYWAY, 'Stop'] })
        .catch(() => 'Stop')
      if (answer !== SHIP_ANYWAY) return { drop: 'cc-proof stopped /' + e.command.name + ': ' + summary }
    }
    const context = 'cc-proof, from the commands that actually ran in this session, not from the model: ' + summary + '.'
    return next({ ...e, context: [...(e.context ?? []), context] })
  }).catch(($, e, next) => next(e))

  on('command.run', { command: 'proof' }, async ($) => {
    const ledger = await ledgerOf($)
    const now = await $.clock.now()
    const { passed, failed, stale, missing } = verdict(ledger, ledger.expected)
    const lines = ['**Verification** (recorded from the commands that ran)', '']
    for (const check of CHECKS) {
      const run = ledger.checks?.[check]
      const state = failed.includes(check) ? 'failed' : stale.includes(check) ? 'stale, ran before the last edit' : passed.includes(check) ? 'passed' : undefined
      if (state) lines.push('- ' + labelOf(check) + ': ' + state + ', `' + run.command + '` ' + ago(now - run.at))
      else if (missing.includes(check)) lines.push('- ' + labelOf(check) + ': not run')
    }
    if (lines.length === 2) lines.push('- no checks recorded in this session')
    return { text: lines.join('\n'), isTextDisplayOnly: true }
  }).catch(() => ({ text: 'cc-proof: /proof failed; claude --debug shows why', isTextDisplayOnly: true }))

  on('session.end', async ($, e, next) => {
    if (e.reason === 'clear') carried = await $.store.get(KEY + e.sessionId).catch(() => undefined)
    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const ledger = await $.store.get(KEY + (await $.session.id()))
    const hasRun = Object.keys(ledger?.checks ?? {}).length > 0
    if (!ledger || (!hasRun && ledger.editedAt === undefined)) return next(e)
    const { passed, failed, stale, missing } = verdict(ledger, ledger.expected)
    const { Box, Text } = $.ui.resolve(e)
    const names = (checks) => CHECKS.filter((check) => checks.includes(check)).map(labelOf).join(', ')
    // Grouped by state, worst first, so one word per state replaces one per check.
    const groups = []
    if (failed.length > 0) groups.push(Text({ color: 'red', bold: true, children: ['✗ ' + names(failed)] }))
    if (stale.length > 0) groups.push(Text({ color: 'yellow', children: ['stale: ' + names(stale)] }))
    if (missing.length > 0) groups.push(Text({ dimColor: true, children: ['not run: ' + names(missing)] }))
    if (passed.length > 0) groups.push(Text({ color: 'green', children: ['✓ ' + names(passed)] }))
    if (groups.length === 0) groups.push(Text({ dimColor: true, children: ['no checks since the last edit'] }))
    const children = [Text({ dimColor: true, children: [LABEL] }), ...groups]
    return Box({ flexDirection: 'row', columnGap: 2, children })
  })
}
