import { expect, it } from "vitest";

import { installCommand } from "@/lib/skill-install";

const SOURCE = { marketplace: "sample-skills", repository: "sample/skills" };

it.each([
  [
    "claude",
    "claude plugin marketplace add sample/skills && claude plugin install sarj-ops@sample-skills",
  ],
  [
    "codex",
    "codex plugin marketplace add sample/skills && codex plugin add sarj-ops@sample-skills",
  ],
  ["pi", "pi install git:github.com/sample/skills"],
] as const)("writes the %s command", (agent, command) => {
  expect(installCommand(agent, SOURCE, { plugin: "sarj-ops" })).toBe(command);
});
