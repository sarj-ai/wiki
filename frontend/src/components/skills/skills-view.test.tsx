import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SkillsView } from "@/components/skills/skills-view";

const navigation = vi.hoisted(() => ({
  replace: vi.fn<(href: string, options: object) => void>(),
  search: "",
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: navigation.replace }),
  useSearchParams: () => new URLSearchParams(navigation.search),
}));

const fetchMock = vi.fn<typeof fetch>();

function skill(name: string, team: string, owner: null | string) {
  return {
    description: `Does ${name}`,
    "has_cover": false,
    name,
    owner,
    plugin: `sarj-${team.toLowerCase()}`,
    "source_url": `https://github.test/${name}`,
    team,
    "updated_at": "2026-06-30T10:00:00Z",
  };
}

const CATALOG = {
  marketplace: "sample-skills",
  repository: "sample/skills",
  skills: [
    skill("plan-trip", "Core", "Sara"),
    skill("tidy-notes", "Ops", null),
  ],
};

function show() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <SkillsView />
    </QueryClientProvider>,
  );
}

const names = () =>
  within(screen.getByRole("table"))
    .getAllByRole("link")
    .map((link) => link.textContent);

describe("SkillsView", () => {
  beforeEach(() => {
    navigation.search = "";
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    fetchMock.mockImplementation(
      async (input) =>
        await Promise.resolve(
          Response.json(
            input === "/api/wiki/skills"
              ? CATALOG
              : {
                  cover: null,
                  files: [{ path: "SKILL.md", text: "Pack light." }],
                  name: "plan-trip",
                },
          ),
        ),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("finds a skill by its owner", async () => {
    show();
    await screen.findByRole("table");
    expect(names()).toEqual(["plan-trip", "tidy-notes"]);

    fireEvent.change(screen.getByLabelText("Search skills"), {
      target: { value: "sara" },
    });

    expect(names()).toEqual(["plan-trip"]);
  });

  it("offers a way back when nothing matches", async () => {
    show();
    await screen.findByRole("table");
    fireEvent.change(screen.getByLabelText("Search skills"), {
      target: { value: "zzz" },
    });

    fireEvent.click(screen.getByRole("button", { name: "Show all skills" }));

    expect(names()).toEqual(["plan-trip", "tidy-notes"]);
  });

  it("opens the skill named in the link", async () => {
    navigation.search = "skill=plan-trip";
    show();

    await expect(screen.findByText("Pack light.")).resolves.toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Next skill" }));

    expect(navigation.replace).toHaveBeenCalledWith(
      "/skills?skill=tidy-notes",
      { scroll: false },
    );
  });

  it("tries again after a failure", async () => {
    fetchMock.mockResolvedValueOnce(Response.json({}, { status: 502 }));
    show();

    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));

    await expect(screen.findByRole("table")).resolves.toBeVisible();
  });
});
