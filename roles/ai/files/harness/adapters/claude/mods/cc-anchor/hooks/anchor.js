// Pure helpers, kept apart from register.js so the tests can reach them without the engine.

// Branch names follow <type>/<TICKET>-<slug>, where TICKET is a Jira key or gh-<number>.
const TICKET = /^[a-z]+\/([A-Z][A-Z0-9]*-\d+|gh-\d+)(?=-|$)/

const ATTENTION = { waiting: 0, busy: 1, idle: 2 }

export function ticketOf(branch) {
  return TICKET.exec(branch ?? '')?.[1]
}

export function slugOf(branch) {
  const rest = (branch ?? '').split('/').slice(1).join('/')
  const ticket = ticketOf(branch)
  const slug = ticket ? rest.slice(ticket.length).replace(/^-/, '') : rest
  return slug.replace(/[-_]+/g, ' ').trim() || undefined
}

export function firstLine(text, max) {
  const line = (text ?? '').split('\n').map((part) => part.trim()).find(Boolean) ?? ''
  return line.length > max ? line.slice(0, max - 1) + '…' : line
}

export function basename(path) {
  return (path ?? '').replace(/\/+$/, '').split('/').pop() || path
}

export function ago(ms) {
  const minutes = Math.floor(ms / 60000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return minutes + 'm ago'
  const hours = Math.floor(minutes / 60)
  return hours < 24 ? hours + 'h ago' : Math.floor(hours / 24) + 'd ago'
}

// Sessions that need the person first, then the ones working, then the rest, newest first within each.
export function byAttention(a, b) {
  return (ATTENTION[a.status] ?? 2) - (ATTENTION[b.status] ?? 2) || (b.updatedAt ?? 0) - (a.updatedAt ?? 0)
}
