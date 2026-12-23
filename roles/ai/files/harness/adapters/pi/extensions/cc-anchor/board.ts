import { execFile } from "node:child_process";
import { randomUUID } from "node:crypto";
import { realpathSync } from "node:fs";
import { basename, dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

const BRIDGE = resolve(dirname(realpathSync(fileURLToPath(import.meta.url))), "../../../../hooks/anchor-board.sh");
const HEARTBEAT_MS = 30_000;
const CALL_TIMEOUT_MS = 1_000;
const TITLE = "Open sessions";
const STATUS = { waiting: "needs you", busy: "working", idle: "idle" } as const;

type Notes = { goal?: string; next?: string };
type Row = Notes & { project: string; branch?: string; status: keyof typeof STATUS; activityAt: number };
type ListedRow = Omit<Row, "activityAt"> & { id: string; harness: "pi" | "claude" };

function bridge(args: string[], row?: Row): Promise<string> {
  return new Promise((resolve, reject) => {
    const child = execFile(BRIDGE, args, { timeout: CALL_TIMEOUT_MS }, (error, stdout) => {
      if (error) reject(error);
      else resolve(stdout);
    });
    child.stdin!.on("error", reject).end(row ? JSON.stringify(row) : undefined);
  });
}

export function registerBoard(pi: ExtensionAPI, readNotes: (ctx: ExtensionContext) => Notes) {
  let live: { id: string; row: Row; timer: ReturnType<typeof setInterval>; pending: Promise<unknown> } | undefined;
  let busy = false;
  let waiting = false;

  function publish(): Promise<unknown> | undefined {
    if (!live) return;
    const { id, row, pending } = live;
    live.pending = pending.then(() => bridge(["publish", "pi", id], row)).catch(() => undefined);
    return live.pending;
  }

  function update(notes: Notes): Promise<unknown> | undefined {
    if (!live) return;
    const status = waiting ? "waiting" : busy ? "busy" : "idle";
    live.row = { ...live.row, goal: notes.goal, next: notes.next, status, activityAt: Date.now() };
    return publish();
  }

  pi.on("session_start", async (_event, ctx) => {
    if (ctx.mode !== "tui" || !ctx.sessionManager.getSessionFile()) return;
    const git = await pi.exec("git", ["branch", "--show-current"], { cwd: ctx.cwd, timeout: CALL_TIMEOUT_MS }).catch(() => undefined);
    busy = false;
    waiting = false;
    live = {
      id: randomUUID(),
      row: { project: basename(ctx.cwd), branch: git?.stdout.trim() || undefined, status: "idle", activityAt: Date.now() },
      timer: setInterval(() => { void publish(); }, HEARTBEAT_MS).unref(),
      pending: Promise.resolve(),
    };
    await update(readNotes(ctx));
  });
  pi.on("session_shutdown", async () => {
    if (!live) return;
    const open = live;
    live = undefined;
    clearInterval(open.timer);
    await open.pending;
    await bridge(["remove", "pi", open.id]).catch(() => undefined);
  });
  pi.on("session_tree", (_event, ctx) => { void update(readNotes(ctx)); });
  pi.on("agent_start", (_event, ctx) => { busy = true; void update(readNotes(ctx)); });
  pi.on("agent_settled", (_event, ctx) => { busy = false; void update(readNotes(ctx)); });
  pi.on("ui_prompt_start", (event, ctx) => {
    if (event.title === TITLE) return;
    waiting = true;
    void update(readNotes(ctx));
  });
  pi.on("ui_prompt_end", (_event, ctx) => {
    if (!waiting) return;
    waiting = false;
    void update(readNotes(ctx));
  });

  pi.registerCommand("board", {
    description: "Show open Claude and Pi sessions",
    handler: async (_args, ctx) => {
      if (ctx.mode !== "tui") return;
      try {
        await live?.pending;
        const rows: ListedRow[] = JSON.parse(await bridge(["list"]));
        if (!rows.length) {
          ctx.ui.notify("No open sessions recorded yet.", "info");
          return;
        }
        await ctx.ui.select(TITLE, rows.map((row) => [
          row.harness === "pi" ? "[Pi]" : "[Claude]",
          row.id === live?.id ? "(this)" : "",
          STATUS[row.status],
          [row.project, row.branch].filter(Boolean).join(" @ "),
          row.goal,
          row.next ? `next: ${row.next}` : "",
        ].filter(Boolean).join("  ")));
      } catch {
        ctx.ui.notify("Session board unavailable.", "warning");
      }
    },
  });

  return update;
}
