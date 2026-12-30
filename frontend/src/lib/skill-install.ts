import type { Skill, SkillCatalog } from "@/types/wiki";

export const AGENTS = [
  { id: "claude", label: "Claude Code" },
  { id: "codex", label: "Codex" },
  { id: "pi", label: "Pi" },
] as const;

export type Agent = (typeof AGENTS)[number];

type Source = Pick<SkillCatalog, "marketplace" | "repository">;

export function installCommand(
  agent: Agent["id"],
  { marketplace, repository }: Source,
  { plugin }: Pick<Skill, "plugin">,
): string {
  const target = `${plugin}@${marketplace}`;
  switch (agent) {
    case "claude":
      return `claude plugin marketplace add ${repository} && claude plugin install ${target}`;
    case "codex":
      return `codex plugin marketplace add ${repository} && codex plugin add ${target}`;
    case "pi":
      return `pi install git:github.com/${repository}`;
  }
}

export function installScope(
  agent: Agent["id"],
  { team }: Pick<Skill, "team">,
): string {
  return agent === "pi"
    ? "It installs every shared skill."
    : `It installs all the ${team} skills.`;
}
