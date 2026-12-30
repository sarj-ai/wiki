import { describe, expect, it } from "vitest";

import { ApiError, RATE_LIMIT_MESSAGE } from "@/lib/api-error";
import {
  addToSharing,
  changeAddedRole,
  changeRole,
  closeToOrganization,
  describeLimits,
  describePersonOrGroup,
  describeSharingFailure,
  keepAccess,
  nameOfOutsideAudience,
  nameOfPersonOrGroup,
  NO_EDITS,
  openToOrganization,
  readSharingChanges,
  rebaseEdits,
  removeAccess,
  type SharingEdits,
} from "@/lib/page-sharing";
import type { PageSharing, PersonOrGroupAccess } from "@/types/wiki";

const DOMAIN = "example.test";
const SARA = invited("sara");
const OMAR = invited("omar", { role: "edit" });
const TEAM = invited("team", { kind: "group" });
const EVERYONE = {
  canChangeRole: true,
  comesFromFolder: false,
  expiresAt: undefined,
  id: "everyone",
  isSearchable: false,
  role: "comment" as const,
};
const PUBLIC_LINK = {
  audience: "anyone_with_link" as const,
  comesFromFolder: false,
  domain: undefined,
  expiresAt: undefined,
  id: "public",
  isSearchable: false,
  role: "view" as const,
};
const SHARING: PageSharing = {
  canBeChanged: true,
  openedOutside: [PUBLIC_LINK],
  organization: undefined,
  owner: { email: `owner@${DOMAIN}`, name: "Owner" },
  peopleAndGroups: [SARA, OMAR, TEAM],
};
const NOTHING = {
  add: [],
  "change_roles": [],
  "open_to_organization": null,
  remove: [],
};

function invited(
  id: string,
  changes: Partial<PersonOrGroupAccess> = {},
): PersonOrGroupAccess {
  return {
    canChangeRole: true,
    comesFromFolder: false,
    email: `${id}@${DOMAIN}`,
    expiresAt: undefined,
    id,
    isOutsideOrganization: false,
    isSearchable: false,
    kind: "person",
    name: undefined,
    role: "comment",
    ...changes,
  };
}

function add(text: string): SharingEdits {
  const added = addToSharing(text, "view", DOMAIN, SHARING, NO_EDITS);
  if ("problem" in added) throw new Error(added.problem);
  return added.edits;
}

function names(count: number): string[] {
  return Array.from({ length: count }, (_, index) => `p${index}`);
}

describe("readSharingChanges", () => {
  it.each<[string, SharingEdits, object]>([
    [
      "a new person",
      add("huda"),
      { add: [{ email: `huda@${DOMAIN}`, role: "view" }] },
    ],
    [
      "a new person whose role was picked again",
      changeAddedRole(add("huda"), `huda@${DOMAIN}`, "edit"),
      { add: [{ email: `huda@${DOMAIN}`, role: "edit" }] },
    ],
    [
      "a new role",
      changeRole(SHARING, NO_EDITS, "sara", "edit"),
      {
        "change_roles": [
          { "permission_id": "sara", role: "edit", "shown_role": "comment" },
        ],
      },
    ],
    [
      "a removal, not the role picked before it",
      removeAccess(changeRole(SHARING, NO_EDITS, "omar", "view"), "omar"),
      { remove: ["omar"] },
    ],
    [
      "a public link that was removed",
      removeAccess(NO_EDITS, "public"),
      { remove: ["public"] },
    ],
    [
      "everyone at the organization",
      openToOrganization(SHARING, NO_EDITS),
      { "open_to_organization": "comment" },
    ],
  ])("sends only %s", (_name, edits, expected) => {
    expect(readSharingChanges(SHARING, edits)).toEqual({
      changes: { ...NOTHING, ...expected },
    });
  });

  it.each<[string, SharingEdits]>([
    ["nothing was touched", NO_EDITS],
    [
      "a role was put back",
      changeRole(
        SHARING,
        changeRole(SHARING, NO_EDITS, "sara", "edit"),
        "sara",
        "comment",
      ),
    ],
    [
      "a removal was undone",
      keepAccess(removeAccess(NO_EDITS, "sara"), "sara"),
    ],
    [
      "opening to everyone was undone",
      closeToOrganization(SHARING, openToOrganization(SHARING, NO_EDITS)),
    ],
  ])("has nothing to send when %s", (_name, edits) => {
    expect(readSharingChanges(SHARING, edits)).toEqual({ changes: undefined });
  });

  it("keeps the organization's role when closing it is undone", () => {
    const open = { ...SHARING, organization: EVERYONE };
    const closed = closeToOrganization(open, NO_EDITS);

    expect(readSharingChanges(open, closed)).toEqual({
      changes: { ...NOTHING, remove: ["everyone"] },
    });
    expect(readSharingChanges(open, openToOrganization(open, closed))).toEqual({
      changes: undefined,
    });
  });

  it.each<[string, SharingEdits, string]>([
    ["add", add(names(21).join(",")), "use a Google Group"],
    [
      "remove",
      { ...NO_EDITS, removedIds: new Set(names(101)) },
      "Remove up to 100",
    ],
  ])("explains when there is too much to %s", (_name, edits, expected) => {
    expect(readSharingChanges(SHARING, edits)).toEqual({
      problem: expect.stringContaining(expected),
    });
  });
});

describe("rebaseEdits", () => {
  it("forgets what was saved and keeps what is left", () => {
    const edits: SharingEdits = {
      ...add("huda, noor"),
      removedIds: new Set(["omar"]),
      roles: new Map([
        ["sara", "view"],
        ["team", "edit"],
      ]),
    };
    const halfway = {
      ...SHARING,
      peopleAndGroups: [
        invited("sara", { role: "view" }),
        TEAM,
        invited("huda", { role: "view" }),
      ],
    };

    expect(rebaseEdits(edits, SHARING, halfway)).toEqual({
      edits: {
        ...NO_EDITS,
        added: [{ email: `noor@${DOMAIN}`, role: "view" }],
        roles: new Map([["team", "edit"]]),
      },
      hasConflict: false,
    });
  });

  it("does not call the publisher's own removal a conflict", () => {
    const edits = removeAccess(
      changeRole(SHARING, NO_EDITS, "omar", "view"),
      "omar",
    );
    const saved = { ...SHARING, peopleAndGroups: [SARA, TEAM] };

    expect(rebaseEdits(edits, SHARING, saved)).toEqual({
      edits: NO_EDITS,
      hasConflict: false,
    });
  });

  it("says a role was dropped even when the person is marked for removal", () => {
    const edits = removeAccess(
      changeRole(SHARING, NO_EDITS, "omar", "view"),
      "omar",
    );
    const moved = {
      ...SHARING,
      peopleAndGroups: [SARA, invited("omar"), TEAM],
    };

    expect(rebaseEdits(edits, SHARING, moved)).toEqual({
      edits: removeAccess(NO_EDITS, "omar"),
      hasConflict: true,
    });
  });

  it("does not remove someone who was let back in after the save", () => {
    const edits = removeAccess(NO_EDITS, "omar");
    const saved = { ...SHARING, peopleAndGroups: [SARA, TEAM] };

    const afterSave = rebaseEdits(edits, SHARING, saved);
    expect(rebaseEdits(afterSave.edits, saved, SHARING)).toEqual({
      edits: NO_EDITS,
      hasConflict: false,
    });
  });

  it.each<[string, SharingEdits, Partial<PageSharing>]>([
    [
      "their role moved",
      changeRole(SHARING, NO_EDITS, "sara", "edit"),
      { peopleAndGroups: [invited("sara", { role: "view" })] },
    ],
    [
      "they are gone",
      changeRole(SHARING, NO_EDITS, "sara", "edit"),
      { peopleAndGroups: [] },
    ],
    [
      "a folder gives their access now",
      changeRole(SHARING, NO_EDITS, "sara", "edit"),
      {
        peopleAndGroups: [
          invited("sara", { canChangeRole: false, comesFromFolder: true }),
        ],
      },
    ],
    [
      "a folder keeps them on the list",
      removeAccess(NO_EDITS, "sara"),
      {
        peopleAndGroups: [
          invited("sara", { canChangeRole: false, comesFromFolder: true }),
        ],
      },
    ],
    [
      "they were added with another role",
      add("huda"),
      { peopleAndGroups: [invited("huda", { role: "edit" })] },
    ],
    [
      "they were added until a date",
      add("huda"),
      {
        peopleAndGroups: [
          invited("huda", {
            expiresAt: "2027-01-03T12:00:00.000Z",
            role: "view",
          }),
        ],
      },
    ],
    [
      "people can find it by searching now",
      { ...NO_EDITS, organizationRole: "comment" },
      { organization: { ...EVERYONE, isSearchable: true } },
    ],
    [
      "it was opened to everyone with another role",
      { ...NO_EDITS, organizationRole: "view" },
      { organization: EVERYONE },
    ],
  ])("drops a choice and says so when %s", (_name, edits, changed) => {
    expect(rebaseEdits(edits, SHARING, { ...SHARING, ...changed })).toEqual({
      edits: NO_EDITS,
      hasConflict: true,
    });
  });
});

describe("describing access", () => {
  it.each<[string, Partial<PersonOrGroupAccess>, string]>([
    ["a colleague", { name: "Sara" }, "sara@example.test"],
    ["a colleague without a name", {}, ""],
    [
      "an outside guest until a date",
      {
        canChangeRole: false,
        email: "guest@outside.test",
        expiresAt: "2027-01-03T12:00:00.000Z",
        isOutsideOrganization: true,
        name: "Guest",
      },
      "guest@outside.test · Outside Sarj · Until Jan 3, 2027",
    ],
    [
      "an outside guest the folder lets in",
      {
        canChangeRole: false,
        comesFromFolder: true,
        isOutsideOrganization: true,
      },
      "Outside Sarj · Shared through its folder, change it in Google Drive",
    ],
    [
      "an audience Google admins made",
      {
        canChangeRole: false,
        email: undefined,
        isOutsideOrganization: undefined,
        kind: "group",
        name: "Sales",
      },
      "May include people outside Sarj",
    ],
  ])("describes %s", (_name, changes, expected) => {
    expect(describePersonOrGroup(invited("sara", changes))).toBe(expected);
  });

  it("says when a link can be found by searching", () => {
    expect(describeLimits({ ...PUBLIC_LINK, isSearchable: true })).toBe(
      "Can find it by searching",
    );
  });

  it("never calls an unnamed person a public link", () => {
    expect(
      nameOfPersonOrGroup({
        email: undefined,
        kind: "person",
        name: undefined,
      }),
    ).toBe("Unknown person");
    expect(nameOfOutsideAudience(PUBLIC_LINK)).toBe("Anyone with the link");
    expect(
      nameOfOutsideAudience({ audience: "domain", domain: "outside.test" }),
    ).toBe("Everyone in outside.test");
  });
});

describe("addToSharing", () => {
  it("accepts names, addresses and any separator, once each", () => {
    expect(add(`Huda, noor@${DOMAIN};huda\nlina`).added).toEqual(
      ["huda", "noor", "lina"].map((name) => ({
        email: `${name}@${DOMAIN}`,
        role: "view",
      })),
    );
  });

  it.each([
    ["huda@outside.test", "is not an @example.test address"],
    ["huda noor", "with a comma between people"],
    ["a".repeat(260), "is not an address"],
    ["sara", "is already on the list"],
    ["owner", "is already on the list"],
  ])("explains why it cannot add %s", (text, expected) => {
    expect(addToSharing(text, "view", DOMAIN, SHARING, NO_EDITS)).toEqual({
      problem: expect.stringContaining(expected),
    });
  });
});

describe("describeSharingFailure", () => {
  it.each([
    [400, "may be partly updated"],
    [403, "nothing changed"],
    [404, "Check it in Google Drive"],
    [409, "may be partly updated"],
    [412, "Nothing was saved"],
    [429, RATE_LIMIT_MESSAGE],
    [502, "may be partly updated"],
  ])("explains status %d", (status, expected) => {
    const error = new ApiError(status, RATE_LIMIT_MESSAGE);

    expect(describeSharingFailure(error)).toContain(expected);
  });
});
