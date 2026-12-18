// Pure helpers, kept apart from register.js so the tests can reach them without the engine.

// The person declining a prompt is a decision, not a step left for them.
const DECLINED = /doesn't want to proceed|user (?:rejected|declined|denied)|rejected by the user/i
const SANDBOXED = /Operation not permitted|sandbox_violations|Sandbox:|deny\(\d+\) (?:file|network)/i
// Syntax a fish prompt reads differently or not at all; such a command runs through bash -c.
const BASH_ONLY = /\$\(|`|\[\[|<<|\$\{|&>|^\s*export\s|\bfunction\s|;\s*(?:do|then)\b/m

export function firstLine(text, max) {
  const line = (text ?? '').split('\n').map((part) => part.trim()).find(Boolean) ?? ''
  return line.length > max ? line.slice(0, max - 1) + '…' : line
}

// What a refused or failed call leaves for the person, or undefined when it leaves nothing.
export function stepOf(tool, input, result) {
  const isDenied = typeof result?.deny === 'string' && !DECLINED.test(result.deny)
  const isSandboxed = result?.isError === true && SANDBOXED.test(result.text ?? '')
  if (!isDenied && !isSandboxed) return undefined
  const kind = isDenied ? 'denied' : 'sandbox'
  const why = firstLine(isDenied ? result.deny : (result.text ?? '').split('\n').find((line) => SANDBOXED.test(line)), 160)
  if (tool === 'Bash') return { kind, command: input.command, why }
  const path = input.file_path ?? input.notebook_path
  return path ? { kind, edit: path, why } : undefined
}

export function forFish(command) {
  if (!BASH_ONLY.test(command)) return command
  return "bash -c '" + command.replace(/\\/g, '\\\\').replace(/'/g, "\\'") + "'"
}

export function basename(path) {
  return (path ?? '').replace(/\/+$/, '').split('/').pop() || path
}
