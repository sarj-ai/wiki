import { describe, expect, it } from "vitest";

import { ApiError, RATE_LIMIT_MESSAGE } from "@/lib/api-error";
import {
  AccessChangedError,
  AccessNotCheckedError,
  type AudienceForm,
  describeAudienceFailure,
  losesAccessOnSave,
  readAudienceForm,
  toAudienceForm,
} from "@/lib/page-audience";
import { ownPage } from "@/lib/wiki-schemas";
import type { PageAccess } from "@/types/wiki";

const DOMAIN = "example.test";
const ONLY_ME: PageAccess = {
  allowsComments: true,
  groups: [],
  hasRolesSetInDrive: false,
  canBeChanged: true,
  hasOtherAccess: false,
  organization: false,
  people: [],
};
const NAMED: AudienceForm = {
  allowsComments: true,
  groups: "",
  kind: "named",
  people: "",
};

describe("readAudienceForm", () => {
  it("accepts names, full addresses and any separator, once each", () => {
    const form = {
      ...NAMED,
      allowsComments: false,
      groups: "team",
      people: " Sara, omar@example.test;\nsara@EXAMPLE.test, ",
    };

    expect(readAudienceForm(form, DOMAIN)).toEqual({
      audience: {
        "allow_comments": false,
        groups: ["team@example.test"],
        kind: "named",
        people: ["sara@example.test", "omar@example.test"],
      },
    });
  });

  it.each([
    ["nobody named", {}, "Add at least one person or group."],
    [
      "a full name, which could be two people",
      { people: "Sara Ahmed" },
      "“sara ahmed” is not an address. Use the part before @example.test, with a comma between people.",
    ],
    [
      "two addresses without a comma",
      { people: "sara@example.test omar@example.test" },
      "“sara@example.test omar@example.test” is not an address. Use the part before @example.test, with a comma between people.",
    ],
    [
      "another company",
      { people: "sara, client@outside.test" },
      "client@outside.test is not an @example.test address.",
    ],
    [
      "a lookalike domain",
      { groups: "team@notexample.test" },
      "team@notexample.test is not an @example.test address.",
    ],
    [
      "more than the wiki can share with",
      { groups: "a,b,c,d,e,f" },
      "Add up to 5 groups. For more people, use a Google Group.",
    ],
  ])("refuses %s", (_name, changes, problem) => {
    expect(readAudienceForm({ ...NAMED, ...changes }, DOMAIN)).toEqual({
      problem,
    });
  });

  it("ignores names left behind when the owner picks another choice", () => {
    const people = "client@outside.test";

    expect(
      readAudienceForm({ ...NAMED, kind: "only_me", people }, DOMAIN),
    ).toEqual({ audience: { kind: "only_me" } });
    expect(
      readAudienceForm({ ...NAMED, kind: "organization", people }, DOMAIN),
    ).toEqual({ audience: { "allow_comments": true, kind: "organization" } });
  });
});

describe("toAudienceForm", () => {
  it.each([
    ["only_me", ONLY_ME],
    ["named", { ...ONLY_ME, people: ["sara@example.test"] }],
    [
      "organization",
      { ...ONLY_ME, organization: true, people: ["sara@example.test"] },
    ],
  ])("starts on %s", (kind, access) => {
    expect(toAudienceForm(access, DOMAIN).kind).toBe(kind);
  });

  it("saves back what it was given", () => {
    const access = {
      ...ONLY_ME,
      groups: ["team@example.test"],
      people: ["omar@example.test", "sara@example.test"],
    };

    expect(readAudienceForm(toAudienceForm(access, DOMAIN), DOMAIN)).toEqual({
      audience: {
        "allow_comments": true,
        groups: access.groups,
        kind: "named",
        people: access.people,
      },
    });
  });
});

describe("losesAccessOnSave", () => {
  it.each([
    ["wiki access only", { people: ["sara@example.test"] }, false],
    ["a public link", { hasOtherAccess: true }, true],
    [
      "an editor",
      { hasRolesSetInDrive: true, people: ["sara@example.test"] },
      true,
    ],
    ["someone outside", { people: ["client@outside.test"] }, true],
  ])("with %s", (_name, changes, expected) => {
    expect(losesAccessOnSave({ ...ONLY_ME, ...changes }, DOMAIN)).toBe(
      expected,
    );
  });
});

describe("access that mixes roles", () => {
  const sara = { email: "sara@example.test", role: "view" };
  const omar = { email: "omar@example.test", role: "comment" };

  it.each([
    ["two people", { organization: null, people: [sara, omar] }, true],
    ["everyone and one person", { organization: "view", people: [omar] }, true],
    ["one role for all", { organization: "comment", people: [omar] }, false],
  ])("warns before saving over %s", (_name, access, expected) => {
    const page = ownPage.parse({
      access: {
        "can_be_changed": true,
        groups: [],
        "has_other_access": false,
        ...access,
      },
      "modified_time": null,
      "page_id": "plan",
      title: "Plan",
    });

    expect(losesAccessOnSave(page.access, DOMAIN)).toBe(expected);
  });
});

describe("describeAudienceFailure", () => {
  it.each([
    [400, "may be partly updated"],
    [403, "nothing changed"],
    [404, "Check it in Google Drive"],
    [409, "may be partly updated"],
    [502, "may be partly updated"],
    [503, "may be partly updated"],
    [429, RATE_LIMIT_MESSAGE],
  ])("explains status %d", (status, expected) => {
    const error = new ApiError(status, RATE_LIMIT_MESSAGE);

    expect(describeAudienceFailure(error)).toContain(expected);
  });

  it.each([
    ["nobody else", {}, "Now it is: only you."],
    [
      "a public link",
      { hasOtherAccess: true },
      "Now it is: others set in Google Drive.",
    ],
    [
      "a viewer beside a public link",
      {
        allowsComments: false,
        hasOtherAccess: true,
        people: ["omar@example.test"],
      },
      "omar@example.test, who can only view, and others set in Google Drive.",
    ],
    [
      "a role lowered to view",
      { allowsComments: false, people: ["omar@example.test"] },
      "omar@example.test, who can only view.",
    ],
    [
      "an editor beside everyone",
      {
        hasRolesSetInDrive: true,
        organization: true,
        people: ["omar@example.test"],
      },
      "everyone at Sarj, omar@example.test, with some roles set in Google Drive.",
    ],
  ])("says who has access when it changed to %s", (_name, access, expected) => {
    const error = new AccessChangedError({ ...ONLY_ME, ...access });

    expect(describeAudienceFailure(error)).toContain(expected);
  });

  it.each([
    [new ApiError(404, "x"), "Check it in Google Drive"],
    [new ApiError(429, RATE_LIMIT_MESSAGE), RATE_LIMIT_MESSAGE],
    [new TypeError("offline"), "so nothing was saved this time"],
  ])("explains a check that failed with %s", (cause, expected) => {
    expect(describeAudienceFailure(new AccessNotCheckedError(cause))).toContain(
      expected,
    );
  });
});
