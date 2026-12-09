// Environment issues travel apart from the outcome, so a harness fault the worker worked
// around still reaches the operator instead of disappearing inside a "done".
type ReportBase = { summary: string; environmentIssues?: string[] };

export type MinionReport =
  | (ReportBase & { outcome: "continue"; nextAction: string })
  | (ReportBase & { outcome: "done"; changedAreas: string[]; checks: string[] })
  | (ReportBase & { outcome: "blocked"; blocker: string });

export interface MinionReporter {
  tool: {
    name: string;
    label: string;
    description: string;
    parameters: Record<string, unknown>;
    executionMode: "sequential";
    execute(toolCallId: string, params: unknown): Promise<{
      content: Array<{ type: "text"; text: string }>;
      details: MinionReport;
      terminate: true;
    }>;
  };
  reset(): void;
  report(): MinionReport | undefined;
}

interface GoalSession {
  prompt(text: string): Promise<void>;
  abort(): Promise<void>;
}

interface GoalLoopOptions {
  goal: string;
  deliverySummary?: string;
  maxCycles: number;
  maxNoProgressCycles: number;
  deadlineAt: number;
  reporter: MinionReporter;
  session: GoalSession;
  signal?: AbortSignal;
  checkCheckout?: () => Promise<string | undefined> | string | undefined;
  onCycle?: (cycle: number, noProgressCycles: number) => Promise<void> | void;
}

export type GoalLoopResult = (
  | { state: "done"; cycles: number; noProgressCycles: number; report: Extract<MinionReport, { outcome: "done" }> }
  | { state: "blocked"; cycles: number; noProgressCycles: number; report: Extract<MinionReport, { outcome: "blocked" }> }
  | { state: "limit-reached" | "aborted"; cycles: number; noProgressCycles: number; result: string }
) & { environmentIssues?: string[] };

const CONTINUATION_PROMPT = "Continue with the next useful action. Call minion_report when this cycle is complete.";
const CORRECTION_PROMPT = "Call minion_report now with this cycle's outcome. Do not perform additional work.";

function nonEmptyString(value: unknown, name: string): string {
  if (typeof value !== "string" || !value.trim()) throw new Error(`${name} must be a non-empty string`);
  return value.trim();
}

function stringArray(value: unknown, name: string): string[] {
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string" || !item.trim())) {
    throw new Error(`${name} must be an array of non-empty strings`);
  }
  return value.map((item) => item.trim());
}

function parseReport(value: unknown): MinionReport {
  if (typeof value !== "object" || value === null) throw new Error("minion_report requires an object");
  const input = value as Record<string, unknown>;
  const summary = nonEmptyString(input.summary, "summary");
  const environmentIssues =
    input.environmentIssues === undefined ? [] : stringArray(input.environmentIssues, "environmentIssues");
  const base = { summary, ...(environmentIssues.length ? { environmentIssues } : {}) };
  if (input.outcome === "continue") {
    return { outcome: "continue", ...base, nextAction: nonEmptyString(input.nextAction, "nextAction") };
  }
  if (input.outcome === "done") {
    return {
      outcome: "done",
      ...base,
      changedAreas: stringArray(input.changedAreas, "changedAreas"),
      checks: stringArray(input.checks, "checks"),
    };
  }
  if (input.outcome === "blocked") {
    return { outcome: "blocked", ...base, blocker: nonEmptyString(input.blocker, "blocker") };
  }
  throw new Error("outcome must be continue, done, or blocked");
}

export function createMinionReporter(): MinionReporter {
  let current: MinionReport | undefined;
  return {
    tool: {
      name: "minion_report",
      label: "Minion report",
      description:
        "End the current Minion cycle as continue, done, or blocked. Whatever the outcome, list in environmentIssues " +
        "anything wrong with the task or environment: a missing file, a credential that fails, a tool that fails silently.",
      parameters: {
        type: "object",
        properties: {
          outcome: { type: "string", enum: ["continue", "done", "blocked"] },
          summary: { type: "string" },
          nextAction: { type: "string" },
          changedAreas: { type: "array", items: { type: "string" } },
          checks: { type: "array", items: { type: "string" } },
          blocker: { type: "string" },
          environmentIssues: { type: "array", items: { type: "string" } },
        },
        required: ["outcome", "summary"],
        additionalProperties: false,
      },
      executionMode: "sequential",
      async execute(_toolCallId, params) {
        if (current) throw new Error("minion_report was already submitted for this cycle");
        current = parseReport(params);
        return {
          content: [{ type: "text", text: `Cycle reported as ${current.outcome}` }],
          details: current,
          terminate: true,
        };
      },
    },
    reset() {
      current = undefined;
    },
    report() {
      return current;
    },
  };
}

function checkoutBlocked(cycles: number, noProgressCycles: number, blocker: string): GoalLoopResult {
  return {
    state: "blocked",
    cycles,
    noProgressCycles,
    report: {
      outcome: "blocked",
      summary: "Minion stopped because the checkout changed outside its tools",
      blocker,
    },
  };
}

// The runner enforces both limits whether or not the worker sees them; showing them lets it
// pace the work and keep time to verify instead of being cut off mid-change.
function budgetLine(cycle: number, maxCycles: number, startedAt: number, deadlineAt: number): string {
  const minutes = (ms: number) => Math.max(0, Math.round(ms / 60_000));
  return [
    `Budget: cycle ${cycle} of ${maxCycles},`,
    `${minutes(Date.now() - startedAt)} of ${minutes(deadlineAt - startedAt)} minutes used.`,
    "The runner stops the session at either limit, so pace the work to finish and verify inside it.",
  ].join(" ");
}

function initialPrompt(goal: string, budget: string, deliverySummary?: string): string {
  return [
    "Work as an unattended Pi coding session in the current checkout.",
    `Approved goal: ${goal}`,
    ...(deliverySummary ? [`Publication authority is fixed for this mission: ${deliverySummary}.`] : []),
    "Make routine in-scope implementation decisions independently and verify observable behavior.",
    "Do not commit, push, or open a PR during implementation; the runner owns any approved delivery after done.",
    "Do not expand the goal. Call minion_report once with done, blocked, or the next useful action.",
    budget,
  ].join("\n");
}

export async function runGoalLoop(options: GoalLoopOptions): Promise<GoalLoopResult> {
  let cycles = 0;
  let noProgressCycles = 0;
  const startedAt = Date.now();
  const environmentIssues: string[] = [];
  let aborted = options.signal?.aborted ?? false;
  let deadlineReached = Date.now() >= options.deadlineAt;
  const abort = () => {
    aborted = true;
    void options.session.abort();
  };
  const reachDeadline = () => {
    deadlineReached = true;
    void options.session.abort();
  };
  const deadlineTimer = deadlineReached ? undefined : setTimeout(reachDeadline, options.deadlineAt - Date.now());
  options.signal?.addEventListener("abort", abort, { once: true });

  const prompt = async (text: string) => {
    try {
      await options.session.prompt(text);
    } catch (error) {
      if (!aborted && !deadlineReached) throw error;
    }
  };

  try {
    const result = await cycleUntilStopped();
    return environmentIssues.length ? { ...result, environmentIssues } : result;
  } finally {
    if (deadlineTimer) clearTimeout(deadlineTimer);
    options.signal?.removeEventListener("abort", abort);
  }

  async function cycleUntilStopped(): Promise<GoalLoopResult> {
    while (cycles < options.maxCycles) {
      if (aborted) return { state: "aborted", cycles, noProgressCycles, result: "SDK session aborted" };
      if (deadlineReached || Date.now() >= options.deadlineAt) {
        return { state: "limit-reached", cycles, noProgressCycles, result: "Runtime limit reached" };
      }
      const beforeCycleBlocker = await options.checkCheckout?.();
      if (beforeCycleBlocker) return checkoutBlocked(cycles, noProgressCycles, beforeCycleBlocker);

      cycles += 1;
      options.reporter.reset();
      await options.onCycle?.(cycles, noProgressCycles);
      const budget = budgetLine(cycles, options.maxCycles, startedAt, options.deadlineAt);
      await prompt(
        cycles === 1
          ? initialPrompt(options.goal, budget, options.deliverySummary)
          : `${CONTINUATION_PROMPT}\n${budget}`,
      );
      if (aborted) return { state: "aborted", cycles, noProgressCycles, result: "SDK session aborted" };
      if (deadlineReached) return { state: "limit-reached", cycles, noProgressCycles, result: "Runtime limit reached" };
      const afterPromptBlocker = await options.checkCheckout?.();
      if (afterPromptBlocker) return checkoutBlocked(cycles, noProgressCycles, afterPromptBlocker);

      let report = options.reporter.report();
      if (!report) {
        await prompt(CORRECTION_PROMPT);
        if (aborted) return { state: "aborted", cycles, noProgressCycles, result: "SDK session aborted" };
        if (deadlineReached) return { state: "limit-reached", cycles, noProgressCycles, result: "Runtime limit reached" };
        const afterCorrectionBlocker = await options.checkCheckout?.();
        if (afterCorrectionBlocker) return checkoutBlocked(cycles, noProgressCycles, afterCorrectionBlocker);
        report = options.reporter.report();
      }

      if (!report) {
        noProgressCycles += 1;
        await options.onCycle?.(cycles, noProgressCycles);
        if (noProgressCycles >= options.maxNoProgressCycles) {
          return {
            state: "blocked",
            cycles,
            noProgressCycles,
            report: {
              outcome: "blocked",
              summary: "Minion stopped after repeated cycles without a valid report",
              blocker: "The worker did not submit minion_report after a correction request",
            },
          };
        }
        continue;
      }

      noProgressCycles = 0;
      if (report.environmentIssues) environmentIssues.push(...report.environmentIssues);
      await options.onCycle?.(cycles, noProgressCycles);
      if (report.outcome === "done") return { state: "done", cycles, noProgressCycles, report };
      if (report.outcome === "blocked") return { state: "blocked", cycles, noProgressCycles, report };
    }

    return {
      state: "limit-reached",
      cycles,
      noProgressCycles,
      result: `Cycle limit reached after ${cycles} cycles`,
    };
  }
}
