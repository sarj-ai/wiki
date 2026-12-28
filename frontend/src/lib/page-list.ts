import { z } from "zod";

import type { PageOwner, VisiblePage } from "@/types/wiki";

export const PageScopeSchema = z.enum(["all", "mine", "shared"]);

export interface PageFilter {
  ownerEmail: string;
  scope: z.output<typeof PageScopeSchema>;
  search: string;
}

export const EVERY_PAGE: PageFilter = {
  ownerEmail: "",
  scope: "all",
  search: "",
};

const NAMED_IN_SUMMARY = 2;

export function filterPages(
  pages: readonly VisiblePage[],
  { ownerEmail, scope, search }: PageFilter,
): VisiblePage[] {
  const words = search.toLocaleLowerCase().split(/\s+/u).filter(Boolean);
  return pages
    .filter(
      (page) =>
        (scope === "all" || page.isMine === (scope === "mine")) &&
        (ownerEmail === "" || page.owner.email === ownerEmail) &&
        matchesWords(page, words),
    )
    .toSorted((a, b) => modifiedAt(b) - modifiedAt(a));
}

export function pageOwners(pages: readonly VisiblePage[]): PageOwner[] {
  const owners = new Map(pages.map((page) => [page.owner.email, page.owner]));
  return owners
    .values()
    .toArray()
    .toSorted((a, b) => a.name.localeCompare(b.name));
}

export function describeAccess({ access, owner }: VisiblePage): {
  detail: string;
  summary: string;
} {
  if (!access) return { detail: "Shared with you", summary: "Shared with you" };
  const invited = [...access.groups, ...access.people];
  const outsiders = invited.filter(
    (email) => emailDomain(email) !== emailDomain(owner.email),
  );
  const listed = access.organization
    ? ["Everyone at Sarj", ...outsiders]
    : invited;
  if (listed.length === 0) {
    const unlisted = access.hasOtherAccess ? "Set in Google Drive" : "Only you";
    return { detail: unlisted, summary: unlisted };
  }
  const shown = listed
    .slice(0, NAMED_IN_SUMMARY)
    .map((name) => name.split("@", 1)[0])
    .join(", ");
  const hidden = listed.length - NAMED_IN_SUMMARY;
  return {
    detail: [
      ...listed,
      ...(access.hasOtherAccess ? ["others set in Google Drive"] : []),
    ].join(", "),
    summary: [
      hidden > 0 ? `${shown} +${hidden}` : shown,
      ...(access.hasOtherAccess ? ["and others"] : []),
    ].join(", "),
  };
}

function emailDomain(email: string): string | undefined {
  return email.split("@", 2)[1];
}

function matchesWords(page: VisiblePage, words: readonly string[]): boolean {
  const text =
    `${page.title} ${page.owner.name} ${page.owner.email}`.toLocaleLowerCase();
  return words.every((word) => text.includes(word));
}

function modifiedAt(page: VisiblePage): number {
  return page.modifiedTime ? Date.parse(page.modifiedTime) : 0;
}
