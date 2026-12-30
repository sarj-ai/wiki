import { describe, expect, it } from "vitest";

import { type PickedFile, readSkillFolder } from "@/lib/skill-folder";

const SKILL =
  "---\nname: plan-trip\ndescription: Plans a trip: fast.\n---\nGo.";

function picked(files: Record<string, string>): PickedFile[] {
  return Object.entries(files).map(([path, text]) => ({
    file: new File([text], path.split("/").at(-1) ?? path),
    path,
  }));
}

describe("readSkillFolder", () => {
  it("reads the name and leaves private files out", async () => {
    const read = await readSkillFolder(
      picked({
        "trip/.env": "SECRET=1",
        "trip/keys/server.pem": "secret",
        "trip/notes/a.md": "é",
        "trip/SKILL.md": SKILL,
      }),
    );

    expect(read).toEqual({
      folder: {
        files: [
          { content: "w6k=", path: "notes/a.md" },
          { content: btoa(SKILL), path: "SKILL.md" },
        ],
        leftOut: 2,
        name: "plan-trip",
      },
      ok: true,
    });
  });

  it.each([
    ["a single file", { "": "" }, "Choose a folder"],
    ["no SKILL.md", { "trip/readme.md": "hi" }, "no SKILL.md"],
    ["a nested SKILL.md", { "trip/inner/SKILL.md": SKILL }, "no SKILL.md"],
    [
      "a name with spaces",
      { "trip/SKILL.md": SKILL.replace("plan-trip", "Plan trip") },
      "lowercase",
    ],
    [
      "no description",
      { "trip/SKILL.md": "---\nname: plan-trip\n---\n" },
      "description",
    ],
    [
      "too much",
      { "trip/big.txt": "x".repeat(600_001), "trip/SKILL.md": SKILL },
      "600 KB",
    ],
  ])("explains a folder with %s", async (_case, files, problem) => {
    const read = await readSkillFolder(picked(files));

    expect(read).toMatchObject({ ok: false });
    expect(read.ok ? "" : read.problem).toContain(problem);
  });
});
