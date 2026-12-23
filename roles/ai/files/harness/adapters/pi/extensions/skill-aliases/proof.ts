import { readFileSync, realpathSync } from "node:fs";
import { createRequire } from "node:module";
import { homedir } from "node:os";
import { dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI, ExtensionCommandContext, ExtensionContext } from "@earendil-works/pi-coding-agent";

// Pi loads the extension through a directory link, but the shared helper is beside its source tree.
const source = realpathSync(fileURLToPath(import.meta.url));
const require = createRequire(source);
const { checksDefined, checksIn, describeVerdict, verdict } = require(
  resolve(dirname(source), "../../../claude/mods/cc-proof/hooks/checks.js"),
);

const KEY = "dotfiles-proof";
const SKIP_OPTION = /^(?:--(?:help|version|dry-run|collect-only|co|list|listTests|if-present|directory|prefix|cwd)(?:=|$)|-[hV]$|-C)/;
const MAKE_SKIP_OPTION = /^(?:--(?:just-print|recon|question|touch|ignore-errors|assume-old|old-file|file|makefile)(?:=|$)|-[^-]*[nqtiof]|(?:MAKEFLAGS|GNUMAKEFLAGS|MFLAGS)=)/;

type Run = { at: number; ok: boolean };
type Evidence = { at: number; check?: never } | (Run & { check: string });

function sessionEvidence(ctx: ExtensionContext) {
  const checks: Record<string, Run> = {};
  let editedAt = 0;
  let clock = 0;
  // Moving the branch cursor does not undo edits to the worktree.
  for (const entry of ctx.sessionManager.getEntries()) {
    if (entry.type !== "custom" || entry.customType !== KEY) continue;
    const evidence = entry.data as Evidence;
    clock = Math.max(clock, evidence.at);
    if (evidence.check === undefined) editedAt = evidence.at;
    else if (!checks[evidence.check] || checks[evidence.check].at < evidence.at) checks[evidence.check] = evidence;
  }
  return { checks, editedAt, clock };
}

function readProjectFile(cwd: string, name: string) {
  try {
    return readFileSync(join(cwd, name), "utf8");
  } catch {
    return undefined;
  }
}

function proofFor(ctx: ExtensionContext) {
  const expected = checksDefined({
    makefile: readProjectFile(ctx.cwd, "Makefile"),
    packageJson: readProjectFile(ctx.cwd, "package.json"),
  });
  return verdict(sessionEvidence(ctx), expected);
}

function checkIn(command: string) {
  // A single exit code cannot prove which parts of a shell expression completed.
  if (!/^[\w./=:+,%@~ \t-]+$/.test(command)) return undefined;
  const words = command.trim().split(/\s+/);
  if (words.some((word) => SKIP_OPTION.test(word))) return undefined;
  if (words.includes("make") && words.some((word) => MAKE_SKIP_OPTION.test(word))) return undefined;
  return checksIn(command)[0] as string | undefined;
}

function realpathOrSelf(path: string) {
  try {
    return realpathSync(path);
  } catch {
    return path;
  }
}

function isProjectFile(cwd: string, path: string) {
  let spelling = path;
  if (path.startsWith("file://")) spelling = fileURLToPath(path);
  else if (path.startsWith("~/")) spelling = join(homedir(), path.slice(2));
  const fromRoot = relative(realpathOrSelf(cwd), realpathOrSelf(resolve(cwd, spelling)));
  return fromRoot !== ".." && !fromRoot.startsWith(`..${sep}`) && !isAbsolute(fromRoot);
}

export function registerProof(pi: ExtensionAPI) {
  let clock = 0;
  const pending = new Map<string, { tool: string; at: number }>();

  function paint(ctx: ExtensionContext) {
    if (ctx.hasUI) ctx.ui.setWidget(KEY, [`proof: ${describeVerdict(proofFor(ctx))}`]);
  }

  pi.on("session_start", (_event, ctx) => {
    clock = sessionEvidence(ctx).clock;
    pending.clear();
    paint(ctx);
  });
  pi.on("session_tree", (_event, ctx) => paint(ctx));
  pi.on("agent_end", () => pending.clear());

  pi.on("tool_call", (event) => {
    if (event.toolName === "bash" || event.toolName === "edit" || event.toolName === "write") {
      pending.set(event.toolCallId, { tool: event.toolName, at: ++clock });
    }
  });

  pi.on("tool_result", (event, ctx) => {
    const call = pending.get(event.toolCallId);
    if (!call || call.tool !== event.toolName) return;
    pending.delete(event.toolCallId);

    let evidence: Evidence;
    if (event.toolName === "bash") {
      const check = typeof event.input.command === "string" && checkIn(event.input.command);
      if (!check) return;
      const data = event.structuredContent;
      const ok = event.isError === false && !!data && typeof data === "object" && "exit_code" in data && data.exit_code === 0;
      evidence = { check, at: call.at, ok };
    } else {
      const path = event.input.path;
      if (event.isError !== false || typeof path !== "string" || !isProjectFile(ctx.cwd, path)) return;
      // A check overlapping a successful write might have read the file before the write landed.
      evidence = { at: ++clock };
    }
    pi.appendEntry(KEY, evidence);
    paint(ctx);
  });

  pi.registerCommand("proof", {
    description: "Show the checks observed by Pi since the last project edit",
    handler: async (_args, ctx) => ctx.ui.notify(`Proof: ${describeVerdict(proofFor(ctx))}`),
  });

  return async function confirmShip(ctx: ExtensionCommandContext) {
    await ctx.waitForIdle();
    const state = proofFor(ctx);
    if (!(state.failed.length || state.stale.length || state.missing.length)) return true;
    return ctx.hasUI && await ctx.ui.confirm("Ship anyway?", describeVerdict(state)) === true;
  };
}
