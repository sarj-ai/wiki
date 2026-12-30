"use client";

import {
  Building2,
  Globe,
  type LucideIcon,
  TriangleAlert,
  User,
  Users,
  X,
} from "lucide-react";
import { useId } from "react";

import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  applyEdits,
  changeAddedRole,
  changeRole,
  describeLimits,
  describePersonOrGroup,
  keepAccess,
  nameOfOutsideAudience,
  nameOfPersonOrGroup,
  removeAccess,
  type SharingEdits,
  withoutAdded,
} from "@/lib/page-sharing";
import type { PageRole, PageSharing, PersonOrGroupAccess } from "@/types/wiki";

interface AccessEditorProps {
  disabled: boolean;
  edits: SharingEdits;
  onEdit: (edits: SharingEdits) => void;
  sharing: PageSharing;
}

const ROLE_LABELS: Readonly<Record<PageRole, string>> = {
  comment: "Commenter",
  edit: "Editor",
  view: "Viewer",
};
const ROLES: readonly PageRole[] = ["view", "comment", "edit"];
export function ArtifactAccessList({
  disabled,
  edits,
  onEdit,
  sharing,
}: Readonly<AccessEditorProps>) {
  const { peopleAndGroups } = applyEdits(sharing, edits);
  const { owner } = sharing;
  return (
    <ul
      aria-label="People and groups with access"
      className="grid max-h-78 grid-cols-1 gap-3 overflow-y-auto"
    >
      {owner ? (
        <AccessRow
          detail={owner.email}
          icon={User}
          name={`${owner.name} (you)`}
        >
          <span className="text-muted-foreground px-3 text-sm">Owner</span>
        </AccessRow>
      ) : null}
      {peopleAndGroups.map((access) => {
        const name = nameOfPersonOrGroup(access);
        return (
          <RemovableRow
            detail={describePersonOrGroup(access)}
            disabled={disabled}
            icon={access.kind === "group" ? Users : User}
            isRemoved={access.isRemoved}
            key={access.id}
            name={name}
            onKeep={() => onEdit(keepAccess(edits, access.id))}
          >
            <AccessRole
              access={access}
              disabled={disabled}
              label={`Role for ${name}`}
              onChange={(role) =>
                onEdit(changeRole(sharing, edits, access.id, role))
              }
            />
            {access.comesFromFolder ? null : (
              <RemoveButton
                disabled={disabled}
                name={name}
                onRemove={() => onEdit(removeAccess(edits, access.id))}
              />
            )}
          </RemovableRow>
        );
      })}
      {edits.added.map(({ email, role }) => (
        <AccessRow
          detail="Added when you save"
          icon={User}
          key={email}
          name={email}
        >
          <RoleSelect
            disabled={disabled}
            label={`Role for ${email}`}
            onChange={(next) => onEdit(changeAddedRole(edits, email, next))}
            role={role}
          />
          <RemoveButton
            disabled={disabled}
            name={email}
            onRemove={() => onEdit(withoutAdded(edits, email))}
          />
        </AccessRow>
      ))}
    </ul>
  );
}

export function AccessOpenedOutside({
  disabled,
  edits,
  onEdit,
  sharing,
}: Readonly<AccessEditorProps>) {
  const titleId = useId();
  const { openedOutside } = applyEdits(sharing, edits);
  if (openedOutside.length === 0) return null;
  return (
    <section
      aria-labelledby={titleId}
      className="border-destructive/40 grid gap-3 rounded-md border p-3"
    >
      <h3 className="flex items-center gap-2 text-sm font-medium" id={titleId}>
        <TriangleAlert className="text-destructive size-4 shrink-0" />
        Also open outside Sarj, set in Google Drive
      </h3>
      <ul className="grid gap-3">
        {openedOutside.map((access) => {
          const name = nameOfOutsideAudience(access);
          return (
            <RemovableRow
              detail={describeLimits(access)}
              disabled={disabled}
              icon={access.audience === "domain" ? Building2 : Globe}
              isRemoved={access.isRemoved}
              key={access.id}
              name={name}
              onKeep={() => onEdit(keepAccess(edits, access.id))}
            >
              <span className="text-sm">{ROLE_LABELS[access.role]}</span>
              {access.comesFromFolder ? null : (
                <Button
                  aria-label={`Remove ${name}`}
                  disabled={disabled}
                  onClick={() => onEdit(removeAccess(edits, access.id))}
                  size="sm"
                  type="button"
                  variant="outline"
                >
                  Remove
                </Button>
              )}
            </RemovableRow>
          );
        })}
      </ul>
    </section>
  );
}

function RemovableRow({
  children,
  detail,
  disabled,
  icon,
  isRemoved,
  name,
  onKeep,
}: Readonly<{
  children: React.ReactNode;
  detail: string;
  disabled: boolean;
  icon: LucideIcon;
  isRemoved: boolean;
  name: string;
  onKeep: () => void;
}>) {
  return isRemoved ? (
    <AccessRow detail="Removed when you save" icon={icon} name={<s>{name}</s>}>
      <Button
        aria-label={`Keep ${name}`}
        disabled={disabled}
        onClick={onKeep}
        size="sm"
        type="button"
        variant="ghost"
      >
        Undo
      </Button>
    </AccessRow>
  ) : (
    <AccessRow detail={detail} icon={icon} name={name}>
      {children}
    </AccessRow>
  );
}

export function AccessRole({
  access,
  disabled,
  label,
  onChange,
}: Readonly<{
  access: Pick<PersonOrGroupAccess, "canChangeRole" | "role">;
  disabled: boolean;
  label: string;
  onChange: (role: PageRole) => void;
}>) {
  return access.canChangeRole ? (
    <RoleSelect
      disabled={disabled}
      label={label}
      onChange={onChange}
      role={access.role}
    />
  ) : (
    <span className="px-3 text-sm">{ROLE_LABELS[access.role]}</span>
  );
}

export function RoleSelect({
  disabled,
  label,
  onChange,
  role,
}: Readonly<{
  disabled: boolean;
  label: string;
  onChange: (role: PageRole) => void;
  role: PageRole;
}>) {
  return (
    <Select
      disabled={disabled}
      onValueChange={(value) => {
        const chosen = ROLES.find((option) => option === value);
        if (chosen) onChange(chosen);
      }}
      value={role}
    >
      <SelectTrigger aria-label={label} className="w-34 shrink-0">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {ROLES.map((option) => (
          <SelectItem key={option} value={option}>
            {ROLE_LABELS[option]}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

function AccessRow({
  children,
  detail,
  icon: Icon,
  name,
}: Readonly<{
  children: React.ReactNode;
  detail: string;
  icon: LucideIcon;
  name: React.ReactNode;
}>) {
  return (
    <li className="flex items-center gap-2">
      <Icon className="text-muted-foreground size-4 shrink-0" />
      <div className="min-w-0 flex-1 text-sm">
        <p className="wrap-anywhere">{name}</p>
        <p className="text-muted-foreground text-xs wrap-anywhere">{detail}</p>
      </div>
      {children}
    </li>
  );
}

function RemoveButton({
  disabled,
  name,
  onRemove,
}: Readonly<{ disabled: boolean; name: string; onRemove: () => void }>) {
  return (
    <Button
      aria-label={`Remove ${name}`}
      disabled={disabled}
      onClick={onRemove}
      size="icon-sm"
      type="button"
      variant="ghost"
    >
      <X />
    </Button>
  );
}
