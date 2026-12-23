import type { ExtensionAPI, ExtensionCommandContext } from "@earendil-works/pi-coding-agent";
import { registerProof } from "./proof.ts";

const SKILLS = {
  commit: "Stage changes and create approved conventional commits",
  pr: "Push the branch and open a pull request or merge request",
  deliver: "Commit, push and open a pull request after one confirmation",
  "cc-fewer-permission-prompts": "Mine transcripts for read-only commands and add them to the shared permission policy",
} as const;

type SkillName = keyof typeof SKILLS;

function skillPrompt(name: SkillName, args: string): string {
  const guidance = args.trim();
  return guidance ? `/skill:${name} ${guidance}` : `/skill:${name}`;
}

function invokeSkill(pi: ExtensionAPI, name: SkillName, args: string, ctx: ExtensionCommandContext): void {
  const prompt = skillPrompt(name, args);
  if (ctx.isIdle()) {
    pi.sendUserMessage(prompt, { expandPromptTemplates: true });
    return;
  }
  pi.sendUserMessage(prompt, { expandPromptTemplates: true, deliverAs: "followUp" });
}

export default function registerSkillAliases(pi: ExtensionAPI): void {
  const confirmShip = registerProof(pi);
  for (const [name, description] of Object.entries(SKILLS) as [SkillName, string][]) {
    pi.registerCommand(name, {
      description,
      handler: async (args, ctx) => {
        if ((name === "pr" || name === "deliver") && !(await confirmShip(ctx))) return;
        invokeSkill(pi, name, args, ctx);
      },
    });
  }
}
