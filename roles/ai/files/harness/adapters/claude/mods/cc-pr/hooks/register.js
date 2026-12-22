const REFRESH_MS = 30 * 1000
// Every mod's band row opens with a label this wide, so the rows line up.
const LABEL = 'pr'.padEnd('next ›'.length)
// The reporter behind the status line and pi's footer; `show` reads its records and never polls.
const SHOW = 'exec "$HOME/.claude/hooks/herdr-sidebar.sh" show --cwd "$1"'

let action = ''
let timer

async function refresh($) {
  const run = await $.process.run(['sh', '-c', SHOW, 'sh', await $.session.cwd()])
  if (run.exitCode !== 0) return
  const found = JSON.parse(run.stdout).action
  if (typeof found !== 'string' || found === action) return
  action = found
  $.ui.invalidate('ui.render')
}

export function register(on) {
  on('session.start', async ($, e, next) => {
    timer?.cancel()
    action = ''
    // A failed read keeps the last answer; the next tick asks again.
    const tick = () => refresh($).catch(() => undefined)
    timer = $.clock.every(REFRESH_MS, tick)
    await tick()
    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (!action) return next(e)
    const { Box, Text } = $.ui.resolve(e)
    // Magenta means "waiting on you" in every mod, so it never shares a colour with a warning.
    return Box({
      flexDirection: 'row',
      columnGap: 2,
      children: [Text({ dimColor: true, children: [LABEL] }), Text({ color: 'magenta', wrap: 'truncate-end', children: [action] })],
    })
  })
}
