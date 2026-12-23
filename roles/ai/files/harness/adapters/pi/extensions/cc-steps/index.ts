import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { GuardrailsPolicyDenial } from "../guardrails/index.ts";

const KEY = "cc-steps";
const RESET = "cc-steps-reset";
const GUARDRAILS_TOOLS = new Set<string>(["Bash", "Write", "Edit", "Agent"] satisfies GuardrailsPolicyDenial["tool"][]);
const PERMISSION_SURFACES = new Map([
  ["bash", "Bash"], ["read", "Read"], ["write", "Write"], ["edit", "Edit"],
  ["mcp", "MCP"], ["skill", "Skill"], ["path", "Path"], ["external_directory", "External directory"],
]);
const OTHER_SURFACE = "Other";
const PERMISSION_TOOLS = new Set([...PERMISSION_SURFACES.values(), OTHER_SURFACE]);

type Refusal = { category: "guardrails" | "permission-system"; tool: string };

function refusal(data: unknown): Refusal | undefined {
  const item = data as Partial<Refusal> | null | undefined;
  if (typeof item?.tool !== "string") return undefined;
  const { category, tool } = item;
  if (category === "guardrails" && GUARDRAILS_TOOLS.has(tool)) return { category, tool };
  if (category === "permission-system" && PERMISSION_TOOLS.has(tool)) return { category, tool };
  return undefined;
}

function current(ctx: ExtensionContext): string[] {
  const rows: string[] = [];
  for (const entry of ctx.sessionManager.getBranch()) {
    if (entry.type !== "custom") continue;
    if (entry.customType === RESET) rows.length = 0;
    if (entry.customType !== KEY) continue;
    const item = refusal(entry.data);
    const time = Date.parse(entry.timestamp);
    if (item && Number.isFinite(time)) rows.push(`${new Date(time).toISOString()}  ${item.tool} (${item.category})`);
  }
  return rows;
}

function show(ctx: ExtensionContext): void {
  if (!ctx.hasUI) return;
  const count = current(ctx).length;
  ctx.ui.setWidget(KEY, count ? [`Policy refusals: ${count}`] : undefined);
}

export default function (pi: ExtensionAPI) {
  let context: ExtensionContext | undefined;
  function restore(_event: unknown, ctx: ExtensionContext): void {
    context = ctx;
    show(ctx);
  }

  function record(item: Refusal): void {
    if (!context) return;
    try {
      pi.appendEntry(KEY, item);
      show(context);
    } catch {
      // Recording is advisory, including when a session or its UI is unavailable.
    }
  }

  pi.on("session_start", restore);
  pi.on("session_tree", restore);
  pi.on("session_shutdown", () => { context = undefined; });
  pi.events.on("guardrails:policy-deny", (data) => {
    const item = refusal(data);
    if (item?.category === "guardrails") record(item);
  });
  pi.events.on("permissions:decision", (data) => {
    const decision = data as { result?: unknown; resolution?: unknown; surface?: unknown } | null | undefined;
    if (decision?.result !== "deny" || decision.resolution !== "policy_deny" || typeof decision.surface !== "string") return;
    record({ category: "permission-system", tool: PERMISSION_SURFACES.get(decision.surface) ?? OTHER_SURFACE });
  });

  pi.registerCommand("steps", {
    description: "Show policy refusals on this branch: /steps [clear]",
    handler: async (args, ctx) => {
      switch (args.trim()) {
        case "":
          ctx.ui.notify(current(ctx).join("\n") || "No policy refusals on this branch.", "info");
          break;
        case "clear":
          pi.appendEntry(RESET);
          show(ctx);
          ctx.ui.notify("Cleared the policy refusal view on this branch.", "info");
          break;
        default:
          ctx.ui.notify("Usage: /steps [clear]", "info");
      }
    },
  });
}
