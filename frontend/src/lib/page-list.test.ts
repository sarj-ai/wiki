import { describe, expect, it } from "vitest";

import {
  describeAccess,
  EVERY_PAGE,
  filterPages,
  pageOwners,
} from "@/lib/page-list";
import type { VisiblePage } from "@/types/wiki";

const ONLY_ME = {
  groups: [],
  hasOtherAccess: false,
  organization: false,
  people: [],
};

function page(id: string, changes: Partial<VisiblePage> = {}): VisiblePage {
  return {
    access: undefined,
    id,
    isMine: false,
    modifiedTime: "2026-12-01T10:00:00Z",
    owner: { email: "sara@example.test", name: "Sara" },
    title: id,
    ...changes,
  };
}

const PAGES = [
  page("roadmap", { title: "Delivery roadmap" }),
  page("draft", {
    access: ONLY_ME,
    isMine: true,
    modifiedTime: "2026-12-03T10:00:00Z",
    owner: { email: "omar@example.test", name: "Omar" },
    title: "Roadmap draft",
  }),
  page("calls", { modifiedTime: null, title: "Failed calls" }),
];

describe("filterPages", () => {
  it.each([
    ["everything, newest update first", {}, ["draft", "roadmap", "calls"]],
    ["my pages", { scope: "mine" as const }, ["draft"]],
    ["shared pages", { scope: "shared" as const }, ["roadmap", "calls"]],
    ["one person", { ownerEmail: "omar@example.test" }, ["draft"]],
    ["words in any order", { search: " ROADMAP delivery" }, ["roadmap"]],
    ["the publisher's name", { search: "omar" }, ["draft"]],
    [
      "a filter nothing matches",
      { scope: "mine" as const, search: "calls" },
      [],
    ],
  ])("lists %s", (_name, filter, expected) => {
    const matching = filterPages(PAGES, { ...EVERY_PAGE, ...filter });

    expect(matching.map(({ id }) => id)).toEqual(expected);
  });
});

describe("pageOwners", () => {
  it("names each publisher once, in order", () => {
    expect(pageOwners(PAGES).map(({ name }) => name)).toEqual(["Omar", "Sara"]);
  });
});

describe("describeAccess", () => {
  it.each([
    ["Shared with you", undefined],
    ["Only you", ONLY_ME],
    ["Everyone at Sarj", { ...ONLY_ME, organization: true }],
    [
      "Everyone at Sarj, and others",
      { ...ONLY_ME, hasOtherAccess: true, organization: true },
    ],
    [
      "Everyone at Sarj, client",
      {
        ...ONLY_ME,
        organization: true,
        people: ["sara@example.test", "client@outside.test"],
      },
    ],
    ["Set in Google Drive", { ...ONLY_ME, hasOtherAccess: true }],
    [
      "team, sara +1",
      {
        ...ONLY_ME,
        groups: ["team@example.test"],
        people: ["sara@example.test", "omar@example.test"],
      },
    ],
  ])("says %s", (summary, access) => {
    expect(describeAccess(page("page", { access })).summary).toBe(summary);
  });

  it("does not hide access added outside the Wiki", () => {
    const access = {
      ...ONLY_ME,
      hasOtherAccess: true,
      people: ["sara@example.test"],
    };

    expect(describeAccess(page("page", { access })).detail).toBe(
      "sara@example.test, others set in Google Drive",
    );
  });
});
