import { stripVTControlCharacters } from "node:util";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { registerBoard } from "./board.ts";

const KEY = "cc-anchor";
const MAX_NOTE_LENGTH = 80;

type Anchor = { goal?: string; next?: string };

function note(args: string): string {
  const line = stripVTControlCharacters(args)
    .split(/[\r\n]/)
    .map((part) => part.trim())
    .find(Boolean) ?? "";
  return line.length > MAX_NOTE_LENGTH ? line.slice(0, MAX_NOTE_LENGTH - 1) + "…" : line;
}

function current(ctx: ExtensionContext): Anchor {
  const entry = ctx.sessionManager.getBranch().findLast((item) => item.type === "custom" && item.customType === KEY);
  return entry?.type === "custom" ? entry.data as Anchor : {};
}

function show(ctx: ExtensionContext, anchor: Anchor): void {
  if (!ctx.hasUI) return;
  const { theme } = ctx.ui;
  const rows = anchor.goal ? [anchor.goal] : [];
  if (anchor.next) rows.push(`${theme.fg("dim", "next ›")}  ${theme.bold(anchor.next)}`);
  else if (anchor.goal) rows.push(theme.fg("dim", "/next <step>"));
  ctx.ui.setWidget(KEY, rows.length ? rows : undefined);
}

export default function (pi: ExtensionAPI) {
  const updateBoard = registerBoard(pi, current);

  async function save(ctx: ExtensionContext, anchor: Anchor): Promise<void> {
    pi.appendEntry(KEY, anchor);
    show(ctx, anchor);
    await updateBoard(anchor);
  }

  pi.on("session_start", (_event, ctx) => show(ctx, current(ctx)));
  pi.on("session_tree", (_event, ctx) => show(ctx, current(ctx)));

  pi.registerCommand("anchor", {
    description: "Set or show the session goal: /anchor [goal]",
    handler: async (args, ctx) => {
      const anchor = current(ctx);
      const goal = note(args);
      if (!goal) {
        ctx.ui.notify(anchor.goal ? `Goal: ${anchor.goal}` : "No goal yet: /anchor <goal>", "info");
        return;
      }
      await save(ctx, { ...anchor, goal });
    },
  });

  pi.registerCommand("next", {
    description: "Set the next step, or clear it: /next [step]",
    handler: async (args, ctx) => {
      const anchor = current(ctx);
      const next = note(args) || undefined;
      if (next !== anchor.next) await save(ctx, { ...anchor, next });
    },
  });
}
