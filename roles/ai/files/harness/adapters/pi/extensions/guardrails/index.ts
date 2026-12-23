/**
 * guardrails - Claude Code's hooks, running in Pi.
 *
 * Shared hook decisions are made by the Python scripts under roles/ai/files/harness/hooks/,
 * which Claude Code runs as hooks and which carry their own pytest suite.
 * This file maps Pi's events onto the JSON they read on stdin and maps their answers back:
 * `tool_call` for PreToolUse, `input` for UserPromptSubmit, `session_start` for SessionStart and
 * `agent_settled` for Stop. Nothing here parses a command, counts a dash, or
 * knows which lint a project runs: a second copy of any of that is a copy that drifts, and the
 * python half is the tested one.
 *
 * Differences between the harnesses are handled here:
 *
 * - Pi's `edit` carries an array of edits where Claude's carries one pair. The oldText and newText
 *   halves are joined before the hook sees them, which preserves its delta rule: a call is blocked
 *   when it adds dashes overall, never when one edit adds what another removes.
 * - Pi has no `attributionSkill`, the per-turn stamp git-skill-gate reads to tell whether the
 *   session is inside the commit or pr skill. `activeSkills` answers that question from Pi's own
 *   session and writes the answer in the shape the hook already parses, so the hook stays the only
 *   thing deciding what a gated command is.
 * - The hook's refusal names Claude's /commit skill and ~/.claude/settings.json. Pi exposes
 *   /commit as an alias, so the actionable message gets the explicit /skill spelling appended.
 * - Claude has three answers to a PreToolUse hook and Pi's `tool_call` has two. The `ask` tier of
 *   cloud-readonly-gate and cli-egress-gate becomes a confirm dialog, for the reasons at
 *   `askedForPermission`.
 * - Pi has no Skill tool. The model loads a skill by reading the SKILL.md its prompt lists, so
 *   that read is written into a transcript as the Skill call Claude would have logged.
 *
 * Which hooks run, on which tools and in what order, is not decided here. It is read from
 * generated/hooks.json, which harness-build renders from policy/hooks.toml, the same table
 * Claude's `settings.hooks` is rendered from. So a hook added there reaches both harnesses, and
 * what stays in this file is keyed by tool or by id: the payload shape per tool, the transcript
 * for git-skill-gate, the ask tier for whichever gate prints one. The hooks the table gives only
 * to Claude have nothing in Pi to attach to: plan-date-stamp.sh is PostToolUse on ExitPlanMode
 * and Pi has no plan mode, and herdr-sidebar.sh names Claude's own permission prompt.
 *
 * One entry in the table is the odd one out: rtk rewrites a command rather than refusing one, so
 * it is a gate in position only. It lives in this file rather than in an extension of its own
 * purely for that position. Pi loads extensions in readdir order and runs every `tool_call`
 * handler in that order, so a separate file's rewrite could land before the gates above ever read
 * the command, and git-skill-gate handed `rtk git commit` is a gate that has quietly stopped
 * matching. Inside one handler every rewrite runs after every gate, whatever order the table
 * lists them in, as a property of the code instead of of the filesystem. One exposure is
 * left standing, and it is the one Claude has as well: another extension's handler running after
 * this one sees the rewritten command, exactly as anything ordered after Claude's hook array
 * does. The extension also renders the rtk opt-in in the footer, mirroring statusline.sh, because
 * a rewrite the caller cannot see is worse than no rewrite.
 *
 * One thing this file cannot reach, and it is the reason for the footer segment below. Every gate
 * here hangs off pi's own `bash`, `write` and `edit`. Under the cursor provider those builtins are
 * hidden from the bridge by default and Cursor's host tools do the work instead, which emits no
 * `tool_call` at all, so the gates go unrun and the session reads exactly like one where every
 * command passed. `PI_CURSOR_EXPOSE_BUILTIN_TOOLS` puts the builtins back on the bridge, but it
 * only offers them beside Cursor's native tools rather than replacing them, and pi's own
 * `--no-tools` / `--exclude-tools` do not reach Cursor's registry. Under that provider these are
 * therefore best-effort even by the standard of the paragraph below.
 *
 * Gate failures refuse the call: a check that could not run is not permission to proceed.
 * Optional rtk rewriting stays best-effort and leaves the original command unchanged on failure.
 * The teammate fence is Pi-specific because Pi does not load skill-scoped Claude hooks.
 * It refuses teammate runs on providers whose tool routing is not covered by Pi's gate.
 */

import { execFileSync, spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { existsSync, lstatSync, readFileSync, realpathSync, writeFileSync } from "node:fs";
import { unlink, writeFile } from "node:fs/promises";
import { homedir, tmpdir } from "node:os";
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

import {
  type ExtensionAPI,
  type ExtensionContext,
  type InputEvent,
  type InputEventResult,
  getAgentDir,
  isToolCallEventType,
  type ToolCallEvent,
  type ToolCallEventResult,
} from "@earendil-works/pi-coding-agent";

// realpath rather than dirname alone: this file is reached through the directory link the ai role
// puts in ~/.pi/agent/extensions/, so the hooks are relative to the link's target, not the link.
const HOOKS_DIR = join(dirname(realpathSync(fileURLToPath(import.meta.url))), "..", "..", "..", "..", "hooks");

// The glyphs and wording these two segments share with Claude Code's statusline.sh, from the
// file both harnesses read. Reached the same way HOOKS_DIR is, and for the same reason: this
// file is loaded through a symlink, and only the realpath leads back into the checkout.
// statusline.ts carries the full reasoning, including why this is read rather than imported.
const VOCABULARY_PATH = join(
  dirname(realpathSync(fileURLToPath(import.meta.url))),
  "..",
  "..",
  "..",
  "..",
  "statusline.json",
);

function vocabulary(): { glyphs?: Record<string, string>; labels?: Record<string, string> } {
  try {
    const parsed: unknown = JSON.parse(readFileSync(VOCABULARY_PATH, "utf8"));
    return typeof parsed === "object" && parsed !== null ? parsed : {};
  } catch {
    // No vocabulary renders no badge text, never a broken gate: nothing below this line can
    // decide whether a tool call is allowed.
    return {};
  }
}

const VOCAB = vocabulary();

function glyph(name: string): string {
  const mark = VOCAB.glyphs?.[name];
  return typeof mark === "string" && mark !== "" ? `${mark} ` : "";
}

function word(name: string): string {
  const found = VOCAB.labels?.[name];
  return typeof found === "string" ? found : "";
}

// Rendered by harness-build beside this extension's adapter, and reached the same way.
const HOOK_TABLE_PATH = join(dirname(realpathSync(fileURLToPath(import.meta.url))), "..", "..", "generated", "hooks.json");

interface HookEntry {
  id: string;
  // Absent on an entry no tool routes: prompt_submit, session_start and stop.
  tools?: string[];
  kind: "gate" | "rewrite";
  script?: string;
  // A shell line run as written, where Claude would run it, instead of a script in hooks/.
  command?: string;
  exec?: string[];
  requires_env?: string;
  env?: Record<string, string>;
  timeout?: number;
}

function isEntry(candidate: unknown): candidate is HookEntry {
  const entry = candidate as Partial<HookEntry> | null;
  if (!entry || typeof entry.id !== "string") return false;
  if (entry.tools !== undefined && (!Array.isArray(entry.tools) || !entry.tools.every((tool) => typeof tool === "string"))) return false;
  if (entry.timeout !== undefined && typeof entry.timeout !== "number") return false;
  if (entry.kind === "gate") return typeof entry.script === "string" || typeof entry.command === "string";
  if (entry.kind === "rewrite") return Array.isArray(entry.exec) && entry.exec.length > 0;
  return false;
}

// Keep load errors as state so Pi still registers the handlers that refuse unchecked calls.
let configurationError: string | undefined;

type HookEvent = "pre_tool" | "prompt_submit" | "session_start" | "stop";

function hookTable(event: HookEvent): HookEntry[] {
  try {
    // Only pre_tool is required: a table with no session or stop hooks has nothing to run there.
    const table = JSON.parse(readFileSync(HOOK_TABLE_PATH, "utf8"));
    const parsed: unknown = table?.[event] ?? (event === "pre_tool" ? undefined : []);
    if (!Array.isArray(parsed) || !parsed.every(isEntry)) {
      throw new Error(`Invalid ${event} hook table`);
    }
    if (event === "pre_tool" && parsed.some((entry) => !entry.tools?.length)) {
      throw new Error("Missing tool routing in pre_tool hook table");
    }
    return parsed;
  } catch (error) {
    configurationError = `Guardrails configuration is unavailable: ${error instanceof Error ? error.message : String(error)}`;
    return [];
  }
}

const PRE_TOOL = hookTable("pre_tool");
const PROMPT_SUBMIT = hookTable("prompt_submit").filter((entry) => entry.kind === "gate");
// Notification-only, as in Claude: a failure is shown and never stops the session or the turn.
const SESSION_START = hookTable("session_start").filter((entry) => entry.kind === "gate");
const STOP = hookTable("stop").filter((entry) => entry.kind === "gate");

// The one gate that reads a transcript, which pi has none of in the shape it parses.
const TRANSCRIPT_GATE = "git-skill-gate";

// Above pre-commit-verify's own 150s ceiling, so its report of a slow lint reaches the caller
// instead of being replaced by this timeout.
const HOOK_TIMEOUT_MS = 180_000;

// Far below the hook ceiling, because a rewriter is answering a different kind of question: a
// rewrite is a parse and a table lookup, so a limit generous enough for a project's full lint
// would buy an rtk that hangs three minutes of stalled session before every single command.
const REWRITE_TIMEOUT_MS = 5_000;

// User messages, where Claude counts stamped assistant events. The unit has to differ because
// the signals do: Claude re-stamps `attributionSkill` on every assistant turn for as long as the
// flow is running, while pi writes its `<skill name="...">` tag exactly once, into the user
// message that invoked it. Counting entries would therefore expire the invocation partway through
// the very flow it opened, since reading a diff and staging spends far more than 30 entries. A
// count of user messages cannot expire mid-flow (a commit flow is one message) and still bounds
// staleness, so an invocation the user has plainly moved on from stops holding the gate open.
const SKILL_WINDOW_USER_MESSAGES = 30;

// The skills git-skill-gate gates on, by name only: which command needs which one stays the hook's
// business, and this list exists solely to be looked for in the session.
const GATED_SKILLS = ["commit", "pr", "deliver"] as const;

interface HookPayload {
  tool_name: "Bash" | "Write" | "Edit" | "Agent";
  tool_input: Record<string, unknown>;
  cwd: string;
  transcript_path?: string;
}

export type GuardrailsPolicyDenial = { category: "guardrails"; tool: HookPayload["tool_name"] };

// Claude's UserPromptSubmit fields that a prompt hook reads.
interface PromptPayload {
  prompt: string;
  cwd: string;
  session_id?: string;
  hook_event_name: "UserPromptSubmit";
}

// Claude's SessionStart and Stop fields that a session hook reads.
interface SessionPayload {
  cwd: string;
  session_id?: string;
  hook_event_name: "SessionStart" | "Stop";
  source?: string;
  transcript_path?: string;
}

interface HookVerdict {
  blocked: boolean;
  policyDenied?: boolean;
  message: string;
  // Only cloud-readonly-gate and cli-egress-gate write anything here: their middle
  // tier is an `ask` decision on stdout with exit 0, which `blocked` alone cannot represent.
  stdout?: string;
}

interface SpawnResult {
  code: number | null;
  stdout: string;
  stderr: string;
}

interface SpawnOptions {
  timeoutMs: number;
  // Left unset to inherit, which is what every gate wants. Only a rewrite passes one, because
  // Claude hands rtk a variable through a settings `env` block that pi's settings have no
  // counterpart for, so the table carries it instead.
  env?: NodeJS.ProcessEnv;
  // Only a `command` entry passes one, since Claude runs those in the session's directory.
  cwd?: string;
}

function spawnJson(exec: string, args: string[], payload: unknown, options: SpawnOptions): Promise<SpawnResult> {
  return new Promise((resolve) => {
    const child = spawn(exec, args, { stdio: ["pipe", "pipe", "pipe"], env: options.env, cwd: options.cwd });
    let stderr = "";
    let stdout = "";
    let settled = false;
    let timer: ReturnType<typeof setTimeout>;

    const finish = (result: SpawnResult) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve(result);
    };

    timer = setTimeout(() => {
      child.kill("SIGKILL");
      finish({ code: null, stdout: "", stderr: `${exec} timed out after ${options.timeoutMs} ms.` });
    }, options.timeoutMs);

    child.stderr.on("data", (chunk) => {
      stderr += String(chunk);
    });
    child.stdout.on("data", (chunk) => {
      stdout += String(chunk);
    });
    child.on("error", (error) => finish({ code: null, stdout: "", stderr: error.message }));
    child.stdin.on("error", (error) => {
      child.kill("SIGKILL");
      finish({ code: null, stdout: "", stderr: error.message });
    });
    child.on("close", (code) => finish({ code, stdout, stderr }));

    child.stdin.end(JSON.stringify(payload));
  });
}

async function runHook(
  name: string,
  payload: HookPayload | PromptPayload | SessionPayload,
  entry?: HookEntry,
): Promise<HookVerdict> {
  const timeoutMs = entry?.timeout ? entry.timeout * 1000 : HOOK_TIMEOUT_MS;
  const { code, stdout, stderr } = entry?.command
    ? await spawnJson("sh", ["-c", entry.command], payload, { timeoutMs, cwd: payload.cwd })
    : await spawnJson(join(HOOKS_DIR, name), [], payload, { timeoutMs });
  if (code !== 0) {
    return {
      blocked: true,
      policyDenied: code === 2,
      message: code === 2 ? stderr.trim() : `Guardrails hook ${name} failed: ${stderr.trim() || `exit ${code ?? "signal"}`}`,
    };
  }
  const output = stdout.trim() ? JSON.parse(stdout)?.hookSpecificOutput : undefined;
  const decision = output?.permissionDecision;
  if (decision === "deny") {
    return { blocked: true, policyDenied: true, message: String(output.permissionDecisionReason || `Denied by ${name}.`) };
  }
  if (decision !== undefined && decision !== "allow" && decision !== "ask") {
    throw new Error(`Invalid permission decision from ${name}`);
  }
  return { blocked: false, message: stderr.trim(), stdout };
}

/**
 * The command a rewrite entry would rather run, or nothing.
 *
 * The one kind of entry that rewrites a call instead of refusing one, which is also why its
 * answer cannot be returned: `ToolCallEventResult` carries a block and a reason and nothing else,
 * and pi's own note on that field says to mutate `event.input` in place instead. The caller does
 * that, last, once every gate has read the original.
 *
 * rtk's entry runs `hook claude` rather than `hook check`, even though `check` prints the bare
 * rewritten command and would be less code here: `check` is a dry run, so rtk's own audit and tee
 * side effects do not fire and RTK_HOOK_AUDIT would be dead weight. Going through the target
 * Claude Code goes through keeps one code path inside rtk for both harnesses.
 *
 * Successful rtk calls may still return no rewrite; failed calls never change the command.
 */
async function rewriteCommand(entry: HookEntry, command: string, cwd: string): Promise<string | undefined> {
  // The opt-in, read the way settings.json and statusline.sh both read it: any non-empty value is
  // on. Checked before the spawn, so a shell that did not opt in pays nothing.
  if (entry.requires_env && !process.env[entry.requires_env]) return undefined;
  if (!command.trim()) return undefined;

  const [exec, ...args] = entry.exec ?? [];
  if (!exec) return undefined;
  try {
    const { code, stdout } = await spawnJson(
      exec,
      args,
      { tool_name: "Bash", tool_input: { command }, cwd },
      { timeoutMs: REWRITE_TIMEOUT_MS, env: { ...process.env, ...entry.env } },
    );
    if (code !== 0 || !stdout.trim()) return undefined;
    const rewritten = JSON.parse(stdout)?.hookSpecificOutput?.updatedInput?.command;
    if (typeof rewritten !== "string" || !rewritten.trim()) return undefined;
    return rewritten === command ? undefined : rewritten;
  } catch {
    return undefined;
  }
}

/**
 * A hook's `ask` decision, which Pi answers with a confirm dialog.
 *
 * Claude Code has three answers to a PreToolUse hook and a `tool_call` handler has two: it
 * returns `{ block }` or nothing. Pi ships no permission prompt of its own, but a handler may
 * await `ctx.ui.confirm`, so the middle tier asks the person at the keyboard exactly as Claude's
 * permission prompt does, and a decline is a refusal.
 *
 * With no UI (print or RPC mode) there is nobody to ask and the call is refused, which is what
 * Claude does with an `ask` in print mode. Those CLIs reach their own credential stores, and the
 * ones the sandbox exempts have this gate as their only guardrail, so an unanswerable question
 * never becomes a yes.
 *
 * The decision is read rather than inferred: the hook prints it as JSON and exits 0, so
 * exit status alone reports the same thing for `ask` and for `allow`.
 */
function askedForPermission(verdict: HookVerdict): string | undefined {
  const raw = verdict.stdout?.trim();
  if (!raw) return undefined;
  try {
    const output = JSON.parse(raw)?.hookSpecificOutput;
    if (output?.permissionDecision !== "ask") return undefined;
    return String(output.permissionDecisionReason || "").trim() || "asked for confirmation";
  } catch {
    // Not every hook prints JSON, and one that prints anything else has not asked.
    return undefined;
  }
}

function textOf(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .filter((block): block is { type: string; text: string } => {
      const candidate = block as { type?: unknown; text?: unknown } | null;
      return !!candidate && candidate.type === "text" && typeof candidate.text === "string";
    })
    .map((block) => block.text)
    .join("\n");
}

/**
 * The skills this session is inside, read from user messages alone.
 *
 * Pi expands `/skill:commit` in place, into a `<skill name="commit" location="...">` block on the
 * user message, so that tag is the invocation. The model reading SKILL.md on its own does not
 * count, which mirrors Claude: `attributionSkill` marks a slash-command flow too. It also keeps
 * the fuzzier signal out, since a session that merely read a skill file, or a tool result quoting
 * one, would otherwise open the gate in the repo where those files live.
 *
 * Only user messages are counted, for the reason at SKILL_WINDOW_USER_MESSAGES: the tag is a
 * one-time invocation marker here, not a per-turn stamp, so windowing over every entry would drop
 * it while the flow it belongs to is still running.
 */
function activeSkills(ctx: ExtensionContext): Set<string> {
  const found = new Set<string>();
  const entries: unknown[] = ctx.sessionManager.getBranch();

  const asked: string[] = [];
  for (const entry of entries) {
    const message = (entry as { message?: { role?: string; content?: unknown } }).message;
    if (message?.role !== "user") continue;
    asked.push(textOf(message.content));
  }

  for (const text of asked.slice(-SKILL_WINDOW_USER_MESSAGES)) {
    for (const skill of GATED_SKILLS) {
      if (text.includes(`<skill name="${skill}"`)) found.add(skill);
    }
  }
  return found;
}

/**
 * Invocation and confirmation evidence, as the JSONL git-skill-gate reads.
 * /deliver uses the shared hook's confirmation logic rather than an unconditional skill stamp.
 *
 * Written even when the set is empty, and that is the load-bearing part: the hook treats a
 * transcript it cannot open as a parse failure and allows the command, so a missing file would
 * turn the gate off rather than closing it. A write failure propagates to the refusing handler
 * instead of invoking the gate without its skill evidence.
 *
 * The name is generated here rather than taken from the tool call. `toolCallId` is whatever the
 * model provider returned, so it crosses a trust boundary before reaching a path: real ids already
 * carry a `|`, one carrying a `/` would make the write fail and silently leave the window
 * unchecked, and one beginning with `../` would write and then unlink a file outside tmpdir.
 */
// The SKILL.md paths pi's prompt advertises, by resolved path, refreshed on every run. Only these
// count as a skill load: a session editing the catalog's own SKILL.md is not invoking that skill.
const listedSkills = new Map<string, string>();

function rememberSkills(skills: readonly { name: string; filePath: string }[] | undefined): void {
  listedSkills.clear();
  for (const skill of skills ?? []) listedSkills.set(resolve(skill.filePath), skill.name);
}

function expandHome(path: string): string {
  return path === "~" || path.startsWith("~/") ? join(homedir(), path.slice(1)) : path;
}

/**
 * The Skill call Claude would have logged for a pi `read` of a listed SKILL.md, or nothing.
 *
 * pi's model loads a skill by reading the file its prompt names, where Claude's calls the Skill
 * tool. git-skill-gate (a model-started /deliver) and skill-recap both look for that call.
 */
function skillCall(block: { type?: string; name?: string; id?: string; arguments?: unknown }, cwd: string) {
  if (block.type !== "toolCall" || block.name !== "read") return [];
  const path = (block.arguments as { path?: unknown } | undefined)?.path;
  if (typeof path !== "string") return [];
  const skill = listedSkills.get(resolve(cwd, expandHome(path)));
  return skill ? [{ type: "tool_use", name: "Skill", id: block.id, input: { skill } }] : [];
}

async function writeTranscript(ctx: ExtensionContext): Promise<string> {
  const path = join(tmpdir(), `pi-guardrails-${randomUUID()}.jsonl`);
  const cwd = ctx.cwd ?? process.cwd();
  const events: unknown[] = [];
  for (const entry of ctx.sessionManager.getBranch()) {
    if (!("message" in entry)) continue;
    const message = entry.message;
    if (message.role === "user") {
      const text = textOf(message.content);
      events.push({
        type: "user",
        isMeta: text.includes("<skill name="),
        message: { content: text.includes('<skill name="deliver"') ? "<command-name>/deliver</command-name>" : text },
      });
    } else if (message.role === "assistant") {
      const content = message.content.flatMap((block) =>
        block.type === "toolCall" && block.name === "ask_user"
          ? [{ type: "tool_use", name: "AskUserQuestion", id: block.id }]
          : skillCall(block, cwd));
      events.push({ type: "assistant", message: { content } });
    } else if (message.role === "toolResult" && message.toolName === "ask_user") {
      events.push({ type: "user", message: { content: [{
        type: "tool_result", tool_use_id: message.toolCallId, is_error: message.isError,
      }] } });
    }
  }
  for (const skill of activeSkills(ctx)) {
    if (skill !== "deliver") events.push({ attributionSkill: skill });
  }
  await writeFile(path, events.map((event) => `${JSON.stringify(event)}\n`).join(""), "utf8");
  return path;
}

function blockResult(verdict: HookVerdict): ToolCallEventResult | undefined {
  if (!verdict.blocked) return undefined;
  const message = verdict.message || "Blocked by a guardrails hook.";
  const translated = message.includes("is blocked outside")
    ? `${message}\n\nIn pi, /commit, /pr and /deliver load /skill:commit, /skill:pr and /skill:deliver. Load the right one, then retry.`
    : message;
  return { block: true, reason: translated };
}

/**
 * A Claude PreToolUse payload for pi's call, or nothing for a tool no hook here reads.
 *
 * Pi's `edit` carries an array of edits where Claude's carries one pair, so the halves are joined
 * for the reason the header gives. The command is copied rather than referenced, so the gates
 * still judge what the caller asked for after a rewrite has changed what runs.
 */
function payloadFor(event: ToolCallEvent, ctx: ExtensionContext): HookPayload | undefined {
  if (isToolCallEventType("write", event)) {
    return {
      tool_name: "Write",
      tool_input: { file_path: event.input.path, content: event.input.content },
      cwd: ctx.cwd,
    };
  }
  if (isToolCallEventType("edit", event)) {
    const edits = event.input.edits ?? [];
    return {
      tool_name: "Edit",
      tool_input: {
        old_string: edits.map((edit) => edit.oldText).join("\n"),
        new_string: edits.map((edit) => edit.newText).join("\n"),
      },
      cwd: ctx.cwd,
    };
  }
  if (isToolCallEventType("bash", event)) {
    return { tool_name: "Bash", tool_input: { command: event.input.command }, cwd: ctx.cwd };
  }
  if (event.toolName === "Agent") {
    const input = event.input as Record<string, unknown>;
    return {
      tool_name: "Agent",
      tool_input: { subagent_type: input.subagent_type },
      cwd: ctx.cwd,
    };
  }
  if (event.toolName === "SubagentWorkflow") {
    const input = event.input as { script?: string; scriptPath?: string; name?: string };
    let workflow = input.script;
    if (input.scriptPath) {
      workflow = readFileSync(resolve(ctx.cwd, input.scriptPath), "utf8");
    } else if (!workflow && input.name) {
      const directories = [join(ctx.cwd, ".pi/workflows"), join(ctx.cwd, ".agents/workflows"),
                           join(getAgentDir(), "workflows")];
      const path = directories.map((directory) => join(directory, `${input.name}.js`)).find(existsSync);
      if (path) workflow = readFileSync(path, "utf8");
    }
    if (!workflow) throw new Error("Use script or scriptPath so guardrails can inspect the workflow before dispatch.");
    return { tool_name: "Agent", tool_input: { workflow }, cwd: ctx.cwd };
  }
  return undefined;
}

async function runGate(
  entry: HookEntry, payload: HookPayload, ctx: ExtensionContext, pi?: ExtensionAPI,
): Promise<ToolCallEventResult | undefined> {
  const transcript = entry.id === TRANSCRIPT_GATE ? await writeTranscript(ctx) : undefined;
  let verdict: HookVerdict;
  try {
    verdict = await runHook(entry.script ?? "", transcript ? { ...payload, transcript_path: transcript } : payload, entry);
  } finally {
    if (transcript) await unlink(transcript).catch(() => {});
  }
  if (verdict.blocked) {
    if (verdict.policyDenied) {
      try {
        const report: GuardrailsPolicyDenial = { category: "guardrails", tool: payload.tool_name };
        pi?.events.emit("guardrails:policy-deny", report);
      } catch {
        // Reporting must not replace the original block or its reason.
      }
    }
    return blockResult(verdict);
  }

  const asked = askedForPermission(verdict);
  if (!asked) return undefined;
  if (!ctx.hasUI) {
    return {
      block: true,
      reason: `${asked}\n\nThis session has no UI to confirm in, so this is refused rather than asked. Run it in a real terminal if you meant it.`,
    };
  }
  const command = (payload.tool_input as { command?: unknown }).command;
  const approved = await ctx.ui.confirm(`${entry.id} asks before running this`, [typeof command === "string" ? command : payload.tool_name, "", asked].join("\n"));
  return approved ? undefined : { block: true, reason: `${asked}\n\nDeclined at the confirmation prompt.` };
}

async function guard(
  event: ToolCallEvent, ctx: ExtensionContext, pi?: ExtensionAPI,
): Promise<ToolCallEventResult | undefined> {
  const payload = payloadFor(event, ctx);
  if (!payload) return undefined;
  if (configurationError) return { block: true, reason: configurationError };
  const toolName = event.toolName === "Agent" || event.toolName === "SubagentWorkflow" ? "subagent" : event.toolName;
  const entries = PRE_TOOL.filter((entry) => entry.tools?.includes(toolName));

  // In table order, stopping at the first refusal: the cheap gates come first there, so a command
  // that was never allowed cannot also spend a project's full lint budget proving itself clean.
  for (const entry of entries) {
    if (entry.kind !== "gate") continue;
    const refusal = await runGate(entry, payload, ctx, pi);
    if (refusal) return refusal;
  }

  // After every gate, and that ordering is the whole reason rewrites live in this file. `payload`
  // still holds what the caller asked for, so every gate judged the real command and only what
  // runs is rewritten.
  if (isToolCallEventType("bash", event)) {
    for (const entry of entries) {
      if (entry.kind !== "rewrite") continue;
      const rewritten = await rewriteCommand(entry, event.input.command, ctx.cwd);
      if (rewritten) event.input.command = rewritten;
    }
  }
  return undefined;
}

const TEAMMATE_EXIT = "teammate-exit";
const TEAMMATE_STORE = ".teammate";
const TEAMMATE_READ_TOOLS = new Set(["read", "ls", "find", "grep"]);
const TEAMMATE_PROVIDERS = new Set(["anthropic", "openai-codex"]);
const TEAMMATE_MODEL_REFUSAL = "teammate needs a Pi-routed model (Anthropic or OpenAI Codex). Switch models or run /teammate-exit.";
const TEAMMATE_TOOL_REFUSAL = "teammate is read-only except for confirmed note writes through Pi's write or edit tool.";

function teammateRouted(ctx: ExtensionContext): boolean {
  return TEAMMATE_PROVIDERS.has(ctx.model?.provider ?? "");
}

function teammateInvocation(text: string): boolean {
  return /^(?:\/skill:teammate(?:\s|$)|<skill name="teammate"(?:[ >]|$))/.test(text);
}

type TeammateMode = "off" | "active" | "unverified" | "unavailable";

function teammateMode(pi: ExtensionAPI, ctx: ExtensionContext, prompt?: string): TeammateMode {
  const classify = (text: string): TeammateMode => {
    const skill = pi.getCommands().find((command) => command.source === "skill" && command.name === "skill:teammate");
    return skill && text.startsWith(`<skill name="teammate" location="${skill.sourceInfo.path}">\n`)
      ? "active" : "unverified";
  };
  try {
    // The expanded prompt is not in the branch yet at before_agent_start.
    if (prompt && teammateInvocation(prompt)) return classify(prompt);
    const entries = ctx.sessionManager.getBranch();
    for (let i = entries.length - 1; i >= 0; i--) {
      const entry = entries[i];
      if (entry.type === "custom" && entry.customType === TEAMMATE_EXIT) return "off";
      if (entry.type !== "message" || entry.message.role !== "user") continue;
      const text = textOf(entry.message.content);
      if (teammateInvocation(text)) return classify(text);
    }
    return "off";
  } catch {
    return "unavailable";
  }
}

function teammateStore(cwd: string): string {
  // Use the main checkout even in a linked worktree. A process-level GIT_DIR must not pick a product.
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.startsWith("GIT_")));
  const output = execFileSync("git", ["rev-parse", "--path-format=absolute", "--git-common-dir"], {
    cwd, env, encoding: "utf8", timeout: REWRITE_TIMEOUT_MS, stdio: ["ignore", "pipe", "pipe"],
  }).replace(/\r?\n$/, "");
  if (!isAbsolute(output) || /[\r\n]/.test(output)) throw new Error("teammate could not resolve the main checkout.");
  const common = realpathSync(output);
  if (basename(common) !== ".git") throw new Error("teammate could not resolve the main checkout.");

  const home = realpathSync(homedir());
  let root = dirname(common);
  for (let i = 0; i < 3 && root !== dirname(root); i++, root = dirname(root)) {
    const fromRootToHome = relative(root, home);
    if (fromRootToHome.split(sep)[0] !== "..") break;
    const store = join(root, TEAMMATE_STORE);
    const dir = lstatSync(store, { throwIfNoEntry: false });
    if (!dir) continue;
    if (!dir.isDirectory()) throw new Error("teammate store is not a real directory.");
    const profile = lstatSync(join(store, "PROFILE.md"), { throwIfNoEntry: false });
    if (!profile) continue;
    if (!profile.isFile() || profile.nlink !== 1) throw new Error("teammate profile is not a regular, unlinked file.");
    return store;
  }
  throw new Error("teammate could not verify a product store with PROFILE.md.");
}

function teammateNote(cwd: string, requested: string): string {
  const store = teammateStore(cwd);
  const target = resolve(realpathSync(cwd), expandHome(requested));
  const path = relative(store, target);
  const parts = path.split(sep);
  if (!path || isAbsolute(path) || parts[0] === ".." || parts[0].toLowerCase() === "evals" || !path.endsWith(".md")) {
    throw new Error(`teammate can only save Markdown notes inside ${store} (excluding evals).`);
  }
  let current = store;
  for (const [index, part] of parts.entries()) {
    current = join(current, part);
    const info = lstatSync(current, { throwIfNoEntry: false });
    if (info && (index === parts.length - 1 ? !info.isFile() || info.nlink !== 1 : !info.isDirectory())) {
      throw new Error("teammate will not write through links or to special files.");
    }
  }
  return target;
}

async function teammateGuard(pi: ExtensionAPI, event: ToolCallEvent, ctx: ExtensionContext): Promise<ToolCallEventResult | undefined> {
  const mode = teammateMode(pi, ctx);
  if (mode === "off") return guard(event, ctx, pi);
  if (mode === "unavailable") return { block: true, reason: "teammate session unavailable; the write fence cannot be verified." };
  const tool = pi.getAllTools().find(({ name }) => name === event.toolName);
  if (event.parentToolCallId || tool?.sourceInfo.source !== "builtin" || tool.sourceInfo.path !== `builtin:${event.toolName}`) {
    return { block: true, reason: TEAMMATE_TOOL_REFUSAL };
  }
  if (TEAMMATE_READ_TOOLS.has(event.toolName)) return undefined;
  if (mode !== "active" || !teammateRouted(ctx)) {
    return { block: true, reason: "teammate cannot verify an active, Pi-routed invocation." };
  }
  if (!isToolCallEventType("write", event) && !isToolCallEventType("edit", event)) {
    return { block: true, reason: TEAMMATE_TOOL_REFUSAL };
  }
  const target = teammateNote(ctx.cwd, event.input.path);
  // Pin the exact path passed to Pi's file tool rather than checking one spelling and writing another.
  event.input.path = target;
  const refusal = await guard(event, ctx, pi);
  if (refusal) return refusal;
  const preview = JSON.stringify(event.input, null, 2);
  if (!ctx.hasUI || await ctx.ui.confirm(`Allow teammate to ${event.toolName} this note?`, preview, { signal: ctx.signal }) !== true) {
    return { block: true, reason: "teammate note save was not explicitly approved." };
  }
  if (ctx.signal?.aborted || !teammateRouted(ctx) || teammateMode(pi, ctx) !== "active" ||
      preview !== JSON.stringify(event.input, null, 2) || teammateNote(ctx.cwd, target) !== target) {
    return { block: true, reason: "teammate could not reverify the approved note save." };
  }
  return undefined;
}

/**
 * Claude's UserPromptSubmit gates, on Pi's `input`.
 *
 * `input` and not `turn_start`, because pi emits it before `/skill:name` is expanded, so a gate
 * reads the prompt as typed, which is what Claude hands its hook. Input another extension sends is
 * left alone: a prompt gate judges what a person typed, and an extension speaking for a skill is
 * that skill's own invocation.
 */
async function guardPrompt(event: InputEvent, ctx: ExtensionContext): Promise<InputEventResult | undefined> {
  if (event.source === "extension") return undefined;
  if (configurationError) {
    ctx.ui.notify(configurationError, "error");
    return { action: "handled" };
  }
  const sessionId = sessionIdOf(ctx);
  publishContext(ctx, sessionId);
  const payload: PromptPayload = { prompt: event.text, cwd: ctx.cwd, session_id: sessionId, hook_event_name: "UserPromptSubmit" };
  for (const entry of PROMPT_SUBMIT) {
    const verdict = await runHook(entry.script ?? "", payload, entry);
    if (verdict.blocked) {
      ctx.ui.notify(verdict.message, "warning");
      return { action: "handled" };
    }
    const output = hookOutput(verdict.stdout);
    if (output.systemMessage) ctx.ui.notify(output.systemMessage, "info");
    if (output.additionalContext) pendingContext.push(output.additionalContext);
  }
  return undefined;
}

// What a prompt hook asked to hand the model, held until the run that prompt starts. Claude adds
// it beside the prompt; pi's `input` cannot, so it rides on `before_agent_start` instead.
const pendingContext: string[] = [];

const CONTEXT_MESSAGE_TYPE = "guardrails-context";

interface HookOutput {
  systemMessage?: string;
  additionalContext?: string;
}

// The two advisory fields Claude reads from a hook's stdout. Anything that is not that JSON says
// nothing, which is how Claude treats it as well.
function hookOutput(stdout: string | undefined): HookOutput {
  if (!stdout?.trim()) return {};
  try {
    const parsed = JSON.parse(stdout);
    const message = parsed?.systemMessage;
    const context = parsed?.hookSpecificOutput?.additionalContext;
    return {
      systemMessage: typeof message === "string" && message ? message : undefined,
      additionalContext: typeof context === "string" && context ? context : undefined,
    };
  } catch {
    return {};
  }
}

function sessionIdOf(ctx: ExtensionContext): string | undefined {
  try {
    return ctx.sessionManager?.getSessionId?.();
  } catch {
    return undefined;
  }
}

/**
 * The context percentage, where context-nudge.sh reads it.
 *
 * In Claude statusline.sh publishes it, because only the status line is told the window size;
 * pi hands it to any extension, so it is written here just before the prompt hooks read it. A
 * reading pi cannot vouch for, as after a compaction, is published as null, never as a guess.
 */
function publishContext(ctx: ExtensionContext, sessionId: string | undefined): void {
  if (!sessionId || !/^[A-Za-z0-9_-]+$/.test(sessionId)) return;
  try {
    const usage = ctx.getContextUsage?.();
    const percent = usage?.percent;
    const pct = typeof percent === "number" ? Math.max(0, Math.min(100, Math.round(percent))) : null;
    writeFileSync(join(tmpdir(), `claude-context-${sessionId}.json`), JSON.stringify({ pct }));
  } catch {
    // An advisory reading never stops a prompt; context-nudge reads a missing file as no nudge.
  }
}

/**
 * The just-finished turn, in the shape skill-recap.sh parses: the last user message as the
 * prompt that opened it, a stamp for each skill that message invoked, and the Skill calls after it.
 */
async function writeTurnTranscript(ctx: ExtensionContext): Promise<string> {
  const path = join(tmpdir(), `pi-guardrails-${randomUUID()}.jsonl`);
  const branch = ctx.sessionManager.getBranch();
  const cwd = ctx.cwd ?? process.cwd();
  let start = -1;
  for (let index = branch.length - 1; index >= 0; index--) {
    const entry = branch[index];
    if ("message" in entry && entry.message.role === "user") {
      start = index;
      break;
    }
  }
  const events: unknown[] = [];
  if (start >= 0) {
    for (const [index, entry] of branch.slice(start).entries()) {
      if (!("message" in entry)) continue;
      const message = entry.message;
      if (index === 0 && message.role === "user") {
        const text = textOf(message.content);
        events.push({ type: "user", promptId: TURN_PROMPT_ID, message: { content: text } });
        for (const match of text.matchAll(/<skill name="([^"]+)"/g)) events.push({ attributionSkill: match[1] });
      } else if (message.role === "assistant") {
        events.push({ type: "assistant", message: { content: message.content.flatMap((block) => skillCall(block, cwd)) } });
      }
    }
  }
  await writeFile(path, events.map((event) => `${JSON.stringify(event)}\n`).join(""), "utf8");
  return path;
}

const TURN_PROMPT_ID = "pi-turn";

async function runSessionHooks(
  entries: HookEntry[],
  payload: SessionPayload,
  ctx: ExtensionContext,
): Promise<void> {
  for (const entry of entries) {
    try {
      const verdict = await runHook(entry.script ?? entry.id, payload, entry);
      if (verdict.blocked) {
        ctx.ui.notify(verdict.message || `Guardrails hook ${entry.id} failed.`, "warning");
        continue;
      }
      const output = hookOutput(verdict.stdout);
      if (output.systemMessage) ctx.ui.notify(output.systemMessage, "info");
    } catch (error) {
      ctx.ui.notify(`Guardrails hook ${entry.id} failed: ${error instanceof Error ? error.message : String(error)}`, "warning");
    }
  }
}

async function sessionStart(reason: string | undefined, ctx: ExtensionContext): Promise<void> {
  if (configurationError || !SESSION_START.length) return;
  await runSessionHooks(SESSION_START, {
    cwd: ctx.cwd, session_id: sessionIdOf(ctx), hook_event_name: "SessionStart", source: reason,
  }, ctx);
}

async function stop(ctx: ExtensionContext): Promise<void> {
  if (configurationError || !STOP.length) return;
  const transcript = await writeTurnTranscript(ctx);
  try {
    await runSessionHooks(STOP, {
      cwd: ctx.cwd, session_id: sessionIdOf(ctx), hook_event_name: "Stop", transcript_path: transcript,
    }, ctx);
  } finally {
    await unlink(transcript).catch(() => {});
  }
}

// Namespaces the footer slot, for the reason velocity.ts records at its own key: pi keys statuses
// by string and last writer wins, and this extension directory holds herdr's extension too.
const RTK_STATUS_KEY = "dotfiles-rtk";
const CURSOR_STATUS_KEY = "dotfiles-cursor";

// The provider whose own host tools do the work, so pi never emits the tool_call every gate above
// is hooked to. Matched on the model rather than on settings.json, because /model switches it
// mid-session and a footer read from a file would then be describing the previous model.
const HOST_TOOL_PROVIDER = "cursor";

// PATH walked rather than a process spawned. This answers a display question, and `rtk --version`
// would spend a child at every session start on something existsSync already knows.
function onPath(name: string): boolean {
  return (process.env.PATH ?? "").split(":").some((dir) => dir !== "" && existsSync(join(dir, name)));
}

/**
 * The rtk opt-in, as statusline.sh shows it in Claude.
 *
 * The same three states and the same three glyphs, deliberately. The segment exists so a session
 * whose commands are being rewritten cannot be mistaken for one whose commands are not, and a
 * second vocabulary for that would cost the recognition the segment is for. Nothing at all when
 * rtk is not installed, since the toggle then describes something that cannot happen either way.
 */
function rtkStatus(ctx: ExtensionContext): string | undefined {
  if (!onPath("rtk")) return undefined;
  const theme = ctx.ui.theme;
  if (process.env.RTK_ENABLE) return `${glyph("rtk")}${theme.fg("success", word("rtkOn"))}`;
  return theme.fg("dim", `${glyph("rtk")}${word("rtkOff")}`);
}

/**
 * That the session is on Cursor, and whether the gates above can see anything while it is.
 *
 * Under the cursor provider, Cursor's own host tools handle shell, files and edits, and pi's
 * builtins are hidden from the bridge unless PI_CURSOR_EXPOSE_BUILTIN_TOOLS is set. A hidden
 * builtin never produces a `tool_call`, so every hook in this file goes unrun and nothing says so:
 * the session looks exactly like one where each command was checked and allowed. That is the
 * failure the warning half exists to make visible.
 *
 * The quiet half is a badge rather than nothing, which is a deliberate reversal of what this
 * segment used to do. Cursor is the provider whose tool calls take a different path through the
 * harness entirely, so which side of that line a session is on is
 * worth a word even when the answer is the good one: a badge that only ever appears when
 * something is wrong cannot be told apart from a badge that failed to render.
 *
 * The exposure only offers pi__bash beside Cursor's native shell rather than replacing it, so even
 * the quiet state is a statement about what is reachable, not a guarantee about what was used.
 */
function cursorStatus(ctx: ExtensionContext): string | undefined {
  if (ctx.model?.provider !== HOST_TOOL_PROVIDER) return undefined;
  const badge = ctx.ui.theme.fg("accent", `${glyph("cursor")}${word("cursor")}`);
  if (process.env.PI_CURSOR_EXPOSE_BUILTIN_TOOLS) return badge;
  return `${badge} ${ctx.ui.theme.fg("warning", `${glyph("warning")}${word("gatesOff")}`)}`;
}

export default function (pi: ExtensionAPI) {
  const unsafeTeammateModel = (ctx: ExtensionContext, prompt?: string) =>
    !teammateRouted(ctx) && teammateMode(pi, ctx, prompt) !== "off";
  const stopUnsafeTeammateRun = (ctx: ExtensionContext) => {
    ctx.abort();
    ctx.ui.notify(TEAMMATE_MODEL_REFUSAL, "warning");
  };

  pi.registerCommand(TEAMMATE_EXIT, {
    description: "Exit teammate read-only mode on the current session branch",
    handler: async (_args, ctx) => {
      if (!ctx.isIdle()) {
        ctx.ui.notify("Wait for teammate to finish or abort the run before exiting its write fence.", "warning");
        return;
      }
      pi.appendEntry(TEAMMATE_EXIT);
      ctx.ui.notify("Exited teammate mode.", "info");
    },
  });

  const paint = (ctx: ExtensionContext) => {
    try {
      // Both segments together, because both are pure reads of state pi already holds. Neither
      // carries a running total, so a repaint is always safe and there is nothing to hand over.
      ctx.ui.setStatus(RTK_STATUS_KEY, rtkStatus(ctx));
      ctx.ui.setStatus(CURSOR_STATUS_KEY, cursorStatus(ctx));
    } catch {
      // A footer segment is never worth interrupting a session for.
    }
  };

  pi.on("session_start", async (event, ctx) => {
    paint(ctx);
    await sessionStart((event as { reason?: string }).reason, ctx);
  });

  pi.on("before_agent_start", async (event, ctx) => {
    if (unsafeTeammateModel(ctx, event.messageType === "user" ? event.prompt : undefined)) {
      stopUnsafeTeammateRun(ctx);
      return;
    }
    rememberSkills(event.systemPromptOptions?.skills);
    if (!pendingContext.length) return undefined;
    const content = pendingContext.splice(0).join("\n\n");
    return { message: { customType: CONTEXT_MESSAGE_TYPE, content, display: false } };
  });

  // Claude's Stop: the end of a run with no retry, compaction or queued message after it. An
  // interrupted run is skipped, as Claude skips Stop on an interrupt.
  pi.on("agent_settled", async (event, ctx) => {
    if (event.aborted) return;
    await stop(ctx);
  });

  // Repainted on a model switch as well, because cursorStatus reads the provider: session_start
  // alone would leave a session that started on a pi-native model showing nothing after /model
  // moved it onto cursor, which is the exact case the segment is for. `ctx` rather than
  // `event.model`, since agent-session assigns the new model before it emits this event.
  pi.on("model_select", async (_event, ctx) => paint(ctx));

  // Recheck before every request, not just at run start: the selected provider can change.
  pi.on("context", async (_event, ctx) => {
    if (unsafeTeammateModel(ctx)) stopUnsafeTeammateRun(ctx);
  });

  pi.on("session_before_compact", async (_event, ctx) => {
    if (unsafeTeammateModel(ctx)) return { cancel: true };
  });

  pi.on("session_before_tree", async (event, ctx) => {
    if (event.preparation.userWantsSummary && unsafeTeammateModel(ctx)) return { cancel: true };
  });

  pi.on("user_bash", async (_event, ctx) => {
    if (teammateMode(pi, ctx) !== "off") {
      return { result: { output: TEAMMATE_TOOL_REFUSAL, exitCode: 1, cancelled: false, truncated: false } };
    }
  });

  pi.on("tool_call", async (event, ctx) => {
    try {
      return await teammateGuard(pi, event, ctx);
    } catch (error) {
      return { block: true, reason: `Guardrails failed: ${error instanceof Error ? error.message : String(error)}` };
    }
  });

  pi.on("input", async (event, ctx) => {
    try {
      if (event.streamingBehavior && teammateInvocation(event.text)) {
        ctx.ui.notify("Start teammate when Pi is idle so the write fence is in place before its first turn.", "warning");
        return { action: "handled" };
      }
      return await guardPrompt(event, ctx);
    } catch (error) {
      ctx.ui.notify(`Guardrails failed: ${error instanceof Error ? error.message : String(error)}`, "error");
      return { action: "handled" };
    }
  });
}
