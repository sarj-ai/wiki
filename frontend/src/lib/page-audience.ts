import { ApiError, SESSION_REFRESH_UNAVAILABLE_MESSAGE } from "@/lib/api-error";
import type { PageAudience } from "@/lib/generated/types.gen";
import { zNamedAudience } from "@/lib/generated/zod.gen";
import type { PageAccess } from "@/types/wiki";

export type AudienceKind = PageAudience["kind"];

export interface AudienceForm {
  allowsComments: boolean;
  groups: string;
  kind: AudienceKind;
  people: string;
}

export function toAudienceForm(
  access: PageAccess,
  domain: string,
): AudienceForm {
  const groups = access.groups.filter((email) => isInDomain(email, domain));
  const people = access.people.filter((email) => isInDomain(email, domain));
  return {
    allowsComments: access.allowsComments,
    groups: groups.join("\n"),
    kind: access.organization
      ? "organization"
      : groups.length + people.length > 0
        ? "named"
        : "only_me",
    people: people.join("\n"),
  };
}

export function losesAccessOnSave(access: PageAccess, domain: string): boolean {
  return (
    access.hasOtherAccess ||
    access.hasRolesSetInDrive ||
    [...access.groups, ...access.people].some(
      (email) => !isInDomain(email, domain),
    )
  );
}

export function readAudienceForm(
  form: AudienceForm,
  domain: string,
): { audience: PageAudience } | { problem: string } {
  if (form.kind === "only_me") return { audience: { kind: "only_me" } };
  const comments = { "allow_comments": form.allowsComments };
  if (form.kind === "organization")
    return { audience: { ...comments, kind: "organization" } };
  const groups = readAddresses(form.groups, domain);
  const people = readAddresses(form.people, domain);
  for (const address of [...people, ...groups]) {
    if (/\s/u.test(address))
      return {
        problem: `“${address}” is not an address. Use the part before @${domain}, with a comma between people.`,
      };
    if (!isInDomain(address, domain))
      return { problem: `${address} is not an @${domain} address.` };
  }
  if (groups.length + people.length === 0)
    return { problem: "Add at least one person or group." };
  const audience = { ...comments, groups, kind: "named" as const, people };
  const issue = zNamedAudience.safeParse(audience).error?.issues[0];
  if (issue?.code === "too_big" && issue.path.length === 1)
    return {
      problem: `Add up to ${issue.maximum} ${issue.path.join(" ")}. For more people, use a Google Group.`,
    };
  return issue ? { problem: issue.message } : { audience };
}

const NOTHING_CHANGED: ReadonlyMap<number, string> = new Map([
  [
    403,
    "Google Drive did not allow this, so nothing changed. If you own the artifact, try again in a minute.",
  ],
  [
    404,
    "The wiki cannot find this artifact in your drives. Check it in Google Drive: it may be deleted, in a folder someone shared with you, or no longer yours.",
  ],
]);
const MAYBE_PARTLY_CHANGED: ReadonlyMap<number, string> = new Map([
  [
    400,
    "Google refused at least one address, so access may be partly updated. Check that each person or group exists, then save again.",
  ],
  [
    409,
    "Google Drive stopped this change, so access may be partly updated. Review who can open it in Google Drive.",
  ],
]);

export class AccessChangedError extends Error {
  readonly accessNow: PageAccess;

  constructor(accessNow: PageAccess) {
    super("Access changed before the save");
    this.accessNow = accessNow;
    this.name = "AccessChangedError";
  }
}

export class AccessNotCheckedError extends Error {
  constructor(cause: unknown) {
    super("Access could not be checked before the save", { cause });
    this.name = "AccessNotCheckedError";
  }
}

export function describeAudienceFailure(error: unknown): string {
  if (error instanceof AccessChangedError)
    return `Access has changed, so nothing was saved this time. Now it is: ${describeAccessNow(error.accessNow)}. Save again to replace that with your choices here.`;
  if (error instanceof AccessNotCheckedError)
    return describeFailure(
      error.cause,
      "The wiki could not check who can open it now, so nothing was saved this time. Try again.",
    );
  return (
    (error instanceof ApiError
      ? MAYBE_PARTLY_CHANGED.get(error.status)
      : undefined) ??
    describeFailure(
      error,
      "The change did not finish, so access may be partly updated. Save again.",
    )
  );
}

export function describeFailure(error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return fallback;
  if (
    error.status === 429 ||
    error.message === SESSION_REFRESH_UNAVAILABLE_MESSAGE
  )
    return error.message;
  return NOTHING_CHANGED.get(error.status) ?? fallback;
}

function describeAccessNow(access: PageAccess): string {
  const listed = [
    ...(access.organization ? ["everyone at Sarj"] : []),
    ...access.groups,
    ...access.people,
  ].join(", ");
  const others = access.hasOtherAccess ? "others set in Google Drive" : "";
  if (listed === "") return others || "only you";
  const role = access.hasRolesSetInDrive
    ? "with some roles set in Google Drive"
    : `who can ${access.allowsComments ? "comment" : "only view"}`;
  return `${listed}, ${role}${others && `, and ${others}`}`;
}

function readAddresses(text: string, domain: string): string[] {
  const names = text
    .toLowerCase()
    .split(/[\n,;]/u)
    .map((name) => name.trim())
    .filter(Boolean);
  return [
    ...new Set(
      names.map((name) => (/[@\s]/u.test(name) ? name : `${name}@${domain}`)),
    ),
  ];
}

function isInDomain(email: string, domain: string): boolean {
  return /^[^@]+@[^@]+$/u.test(email) && email.endsWith(`@${domain}`);
}
