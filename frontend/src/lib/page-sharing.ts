import { ApiError, SESSION_REFRESH_UNAVAILABLE_MESSAGE } from "@/lib/api-error";
import type { NewGrant, SharingChanges } from "@/lib/generated/types.gen";
import { zNewGrant, zSharingChanges } from "@/lib/generated/zod.gen";
import type {
  DriveAccess,
  OutsideAccess,
  PageRole,
  PageSharing,
  PersonOrGroupAccess,
} from "@/types/wiki";

export interface SharingEdits {
  added: readonly NewGrant[];
  organizationRole: PageRole | undefined;
  removedIds: ReadonlySet<string>;
  roles: ReadonlyMap<string, PageRole>;
}

export const NO_EDITS: SharingEdits = {
  added: [],
  organizationRole: undefined,
  removedIds: new Set(),
  roles: new Map(),
};

export function applyEdits(sharing: PageSharing, edits: SharingEdits) {
  const organization =
    sharing.organization && !edits.removedIds.has(sharing.organization.id)
      ? {
          ...sharing.organization,
          role:
            edits.roles.get(sharing.organization.id) ??
            sharing.organization.role,
        }
      : undefined;
  return {
    openedOutside: sharing.openedOutside.map((access) => ({
      ...access,
      isRemoved: edits.removedIds.has(access.id),
    })),
    organization,
    organizationRole: organization?.role ?? edits.organizationRole,
    peopleAndGroups: sharing.peopleAndGroups
      .map((access) => ({
        ...access,
        isRemoved: edits.removedIds.has(access.id),
        role: edits.roles.get(access.id) ?? access.role,
      }))
      .toSorted((a, b) =>
        nameOfPersonOrGroup(a).localeCompare(nameOfPersonOrGroup(b)),
      ),
  };
}

export function rebaseEdits(
  edits: SharingEdits,
  shown: PageSharing,
  sharing: PageSharing,
): { edits: SharingEdits; hasConflict: boolean } {
  const { organization } = sharing;
  const shownRoles = new Map(
    accessWithRoles(shown).map(({ id, role }) => [id, role]),
  );
  const withRoles = new Map(
    accessWithRoles(sharing).map((access) => [access.id, access]),
  );
  const comesFromFolder = new Map(
    [...accessWithRoles(sharing), ...sharing.openedOutside].map((access) => [
      access.id,
      access.comesFromFolder,
    ]),
  );
  const invited = new Map(
    sharing.peopleAndGroups.map((access) => [access.email, access]),
  );
  const isUnchanged = (id: string) => {
    const access = withRoles.get(id);
    return access?.canChangeRole === true && access.role === shownRoles.get(id);
  };
  const conflicts = [
    ...[...edits.roles]
      .filter(([id]) => !edits.removedIds.has(id) || withRoles.has(id))
      .map(
        ([id, role]) => !isUnchanged(id) && withRoles.get(id)?.role !== role,
      ),
    ...edits.added.map(({ email, role }) =>
      givesOtherAccess(invited.get(email), role),
    ),
    edits.organizationRole !== undefined &&
      givesOtherAccess(organization, edits.organizationRole),
    [...edits.removedIds].some((id) => comesFromFolder.get(id)),
  ];
  return {
    edits: {
      added: edits.added.filter(({ email }) => !invited.has(email)),
      organizationRole: organization ? undefined : edits.organizationRole,
      removedIds: new Set(
        [...edits.removedIds].filter((id) => comesFromFolder.get(id) === false),
      ),
      roles: new Map(
        [...edits.roles].filter(
          ([id, role]) => isUnchanged(id) && withRoles.get(id)?.role !== role,
        ),
      ),
    },
    hasConflict: conflicts.includes(true),
  };
}

const TOO_MANY: ReadonlyMap<unknown, (maximum: bigint | number) => string> =
  new Map([
    [
      "add",
      (maximum) =>
        `Add up to ${maximum} people and groups at a time. For more people, use a Google Group.`,
    ],
    ["change_roles", (maximum) => `Change up to ${maximum} roles at a time.`],
    ["remove", (maximum) => `Remove up to ${maximum} at a time.`],
  ]);

export function readSharingChanges(
  sharing: PageSharing,
  edits: SharingEdits,
): { changes: SharingChanges | undefined } | { problem: string } {
  const { added, organizationRole, removedIds, roles } = edits;
  const roleChanges = accessWithRoles(sharing).flatMap(
    ({ id, role: shownRole }) => {
      const role = roles.get(id);
      return role === undefined || removedIds.has(id)
        ? []
        : { "permission_id": id, role, "shown_role": shownRole };
    },
  );
  const changesCount = added.length + roleChanges.length + removedIds.size;
  if (changesCount === 0 && !organizationRole) return { changes: undefined };
  const changes = {
    add: [...added],
    "change_roles": roleChanges,
    "open_to_organization": organizationRole ?? null,
    remove: [...removedIds],
  };
  const issue = zSharingChanges.safeParse(changes).error?.issues[0];
  if (!issue) return { changes };
  const describeTooMany =
    issue.path.length === 1 ? TOO_MANY.get(issue.path[0]) : undefined;
  return {
    problem:
      issue.code === "too_big" && describeTooMany
        ? describeTooMany(issue.maximum)
        : issue.message,
  };
}

export function addToSharing(
  text: string,
  role: PageRole,
  domain: string,
  sharing: PageSharing,
  edits: SharingEdits,
): { edits: SharingEdits } | { problem: string } {
  const alreadyListed = new Set([
    sharing.owner?.email,
    ...sharing.peopleAndGroups.map(({ email }) => email),
    ...edits.added.map(({ email }) => email),
  ]);
  const emails = readAddresses(text, domain);
  for (const email of emails) {
    if (!zNewGrant.shape.email.safeParse(email).success)
      return {
        problem: `“${email}” is not an address. Use the part before @${domain}, with a comma between people.`,
      };
    if (!isInDomain(email, domain))
      return { problem: `${email} is not an @${domain} address.` };
    if (alreadyListed.has(email))
      return { problem: `${email} is already on the list.` };
  }
  const added = emails.map((email) => ({ email, role }));
  return { edits: { ...edits, added: [...edits.added, ...added] } };
}

export function changeRole(
  sharing: PageSharing,
  edits: SharingEdits,
  id: string,
  role: PageRole,
): SharingEdits {
  const savedRole = accessWithRoles(sharing).find(
    (access) => access.id === id,
  )?.role;
  const otherRoles = [...edits.roles].filter(([other]) => other !== id);
  return {
    ...edits,
    roles: new Map(
      role === savedRole ? otherRoles : [...otherRoles, [id, role]],
    ),
  };
}

export function removeAccess(edits: SharingEdits, id: string): SharingEdits {
  return { ...edits, removedIds: new Set([...edits.removedIds, id]) };
}

export function keepAccess(edits: SharingEdits, id: string): SharingEdits {
  return {
    ...edits,
    removedIds: new Set(
      [...edits.removedIds].filter((removedId) => removedId !== id),
    ),
  };
}

export function changeAddedRole(
  edits: SharingEdits,
  email: string,
  role: PageRole,
): SharingEdits {
  return {
    ...edits,
    added: edits.added.map((added) =>
      added.email === email ? { email, role } : added,
    ),
  };
}

export function withoutAdded(edits: SharingEdits, address: string) {
  return {
    ...edits,
    added: edits.added.filter(({ email }) => email !== address),
  };
}

export function openToOrganization(
  { organization }: PageSharing,
  edits: SharingEdits,
): SharingEdits {
  return organization
    ? keepAccess(edits, organization.id)
    : { ...edits, organizationRole: "comment" };
}

export function changeOrganizationRole(
  sharing: PageSharing,
  edits: SharingEdits,
  role: PageRole,
): SharingEdits {
  const { organization } = applyEdits(sharing, edits);
  return organization
    ? changeRole(sharing, edits, organization.id, role)
    : { ...edits, organizationRole: role };
}

export function closeToOrganization(
  { organization }: PageSharing,
  edits: SharingEdits,
): SharingEdits {
  return organization
    ? removeAccess(edits, organization.id)
    : { ...edits, organizationRole: undefined };
}

export function nameOfPersonOrGroup({
  email,
  kind,
  name,
}: Pick<PersonOrGroupAccess, "email" | "kind" | "name">): string {
  return name ?? email ?? `Unknown ${kind}`;
}

export function describePersonOrGroup(access: PersonOrGroupAccess): string {
  const { email, isOutsideOrganization, kind, name } = access;
  return [
    name && email,
    isOutsideOrganization && "Outside Sarj",
    isOutsideOrganization === undefined &&
      (kind === "group"
        ? "May include people outside Sarj"
        : "May be outside Sarj"),
    describeLimits(access),
  ]
    .filter(Boolean)
    .join(" · ");
}

export function nameOfOutsideAudience({
  audience,
  domain,
}: Pick<OutsideAccess, "audience" | "domain">): string {
  return audience === "domain"
    ? `Everyone in ${domain ?? "another organization"}`
    : "Anyone with the link";
}

export function describeLimits({
  comesFromFolder,
  expiresAt,
  isSearchable,
}: DriveAccess): string {
  return [
    isSearchable && "Can find it by searching",
    comesFromFolder && "Shared through its folder, change it in Google Drive",
    expiresAt !== undefined &&
      `Until ${EXPIRY_FORMAT.format(new Date(expiresAt))}`,
  ]
    .filter(Boolean)
    .join(" · ");
}

const EXPIRY_FORMAT = new Intl.DateTimeFormat("en", {
  day: "numeric",
  month: "short",
  year: "numeric",
});

export const EDITS_DROPPED =
  "Some of your choices were dropped, because this access was changed in Google Drive meanwhile.";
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
const SHARING_NOT_SAVED: ReadonlyMap<number, string> = new Map([
  [
    400,
    "Google refused at least one address, so access may be partly updated. Check that each new person or group exists, then save again.",
  ],
  [
    409,
    "Google Drive stopped this change, so access may be partly updated. Review who can open it in Google Drive.",
  ],
  [
    412,
    "Nothing was saved, because access was changed in Google Drive while this was open. Check the list, then save again.",
  ],
]);

export function describeSharingFailure(error: unknown): string {
  return (
    (error instanceof ApiError
      ? SHARING_NOT_SAVED.get(error.status)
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

function givesOtherAccess(access: DriveAccess | undefined, role: PageRole) {
  return (
    access !== undefined &&
    (access.role !== role ||
      access.isSearchable ||
      access.expiresAt !== undefined)
  );
}

function accessWithRoles({ organization, peopleAndGroups }: PageSharing) {
  return organization ? [...peopleAndGroups, organization] : peopleAndGroups;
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
