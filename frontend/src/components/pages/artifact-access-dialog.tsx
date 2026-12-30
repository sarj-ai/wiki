"use client";

import { useState } from "react";
import { toast } from "sonner";

import {
  AccessOpenedOutside,
  AccessRole,
  ArtifactAccessList,
  RoleSelect,
} from "@/components/pages/artifact-access-list";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { useCurrentUser } from "@/hooks/use-current-user";
import { useChangePageSharing } from "@/hooks/use-page-mutations";
import { usePageSharing } from "@/hooks/use-wiki-tree";
import { openUrlFor } from "@/lib/file-urls";
import {
  addToSharing,
  applyEdits,
  changeOrganizationRole,
  closeToOrganization,
  describeFailure,
  describeLimits,
  describeSharingFailure,
  EDITS_DROPPED,
  NO_EDITS,
  openToOrganization,
  readSharingChanges,
  rebaseEdits,
  type SharingEdits,
} from "@/lib/page-sharing";
import { MIME_HTML, type PageRole, type PageSharing } from "@/types/wiki";

type ChangePageSharing = ReturnType<typeof useChangePageSharing>;

export function ArtifactAccessDialog({
  onOpenChange,
  open,
  page,
}: Readonly<{
  onOpenChange: (open: boolean) => void;
  open: boolean;
  page: { id: string; title: string };
}>) {
  const changeSharing = useChangePageSharing(page.id);
  return (
    <Dialog
      onOpenChange={(next) => {
        if (!changeSharing.isPending) onOpenChange(next);
      }}
      open={open}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Who can open this artifact?</DialogTitle>
          <DialogDescription className="line-clamp-2 wrap-anywhere">
            {page.title}
          </DialogDescription>
        </DialogHeader>
        <CurrentSharing
          changeSharing={changeSharing}
          onClose={() => onOpenChange(false)}
          pageId={page.id}
        />
      </DialogContent>
    </Dialog>
  );
}

function CurrentSharing({
  changeSharing,
  onClose,
  pageId,
}: Readonly<{
  changeSharing: ChangePageSharing;
  onClose: () => void;
  pageId: string;
}>) {
  const user = useCurrentUser();
  const sharing = usePageSharing(pageId);
  const domain = user.data?.email.split("@")[1];
  if (sharing.data && !sharing.data.canBeChanged)
    return <SharedInGoogleDrive pageId={pageId} />;
  if (sharing.data && domain !== undefined)
    return (
      <SharingForm
        changeSharing={changeSharing}
        domain={domain}
        onClose={onClose}
        sharing={sharing.data}
      />
    );
  if (sharing.isFetching || user.isFetching)
    return (
      <p className="text-muted-foreground text-sm" role="status">
        Checking who can open it now…
      </p>
    );
  return (
    <p className="text-destructive text-sm" role="alert">
      {describeFailure(
        sharing.error ?? user.error,
        "The wiki could not check who can open it. Close this and try again.",
      )}
    </p>
  );
}

function SharedInGoogleDrive({ pageId }: Readonly<{ pageId: string }>) {
  return (
    <div className="grid gap-4 text-sm">
      <p>
        This artifact is in a shared drive, or someone else owns the file now.
        Only Google Drive can change who opens it.
      </p>
      <Button asChild className="justify-self-start" variant="outline">
        <a
          href={openUrlFor(MIME_HTML, pageId)}
          rel="noopener noreferrer"
          target="_blank"
        >
          Open in Google Drive
        </a>
      </Button>
    </div>
  );
}

function SharingForm({
  changeSharing,
  domain,
  onClose,
  sharing,
}: Readonly<{
  changeSharing: ChangePageSharing;
  domain: string;
  onClose: () => void;
  sharing: PageSharing;
}>) {
  const [edits, setEdits] = useState(NO_EDITS);
  const [hasDroppedEdits, setHasDroppedEdits] = useState(false);
  const [shown, setShown] = useState(sharing);
  const [typed, setTyped] = useState("");
  const [newRole, setNewRole] = useState<PageRole>("comment");
  const [problem, setProblem] = useState<string>();
  const isSaving = changeSharing.isPending;
  if (shown !== sharing) {
    const rebased = rebaseEdits(edits, shown, sharing);
    setShown(sharing);
    setEdits(rebased.edits);
    if (rebased.hasConflict) setHasDroppedEdits(true);
  }
  const edit = (next: SharingEdits) => {
    setEdits(next);
    setHasDroppedEdits(false);
    setProblem(undefined);
  };
  const addTyped = (): SharingEdits | undefined => {
    const added = addToSharing(typed, newRole, domain, sharing, edits);
    if ("problem" in added) {
      setProblem(added.problem);
      return undefined;
    }
    edit(added.edits);
    setTyped("");
    return added.edits;
  };
  const save = () => {
    const finalEdits = addTyped();
    if (!finalEdits) return;
    const read = readSharingChanges(sharing, finalEdits);
    if ("problem" in read) {
      setProblem(read.problem);
      return;
    }
    if (!read.changes) {
      onClose();
      return;
    }
    changeSharing.mutate(read.changes, {
      onError: (error) => setProblem(describeSharingFailure(error)),
      onSuccess: () => {
        toast.success("Access updated");
        onClose();
      },
    });
  };
  return (
    <form
      className="grid min-w-0 grid-cols-1 gap-5"
      onSubmit={(event) => {
        event.preventDefault();
        save();
      }}
    >
      <div className="grid gap-1.5">
        <Label htmlFor="artifact-new-access">Add people or groups</Label>
        <div className="flex flex-wrap gap-2">
          <Input
            autoCapitalize="none"
            className="min-w-40 flex-1"
            disabled={isSaving}
            id="artifact-new-access"
            onChange={(event) => {
              setTyped(event.target.value);
              setProblem(undefined);
            }}
            onKeyDown={(event) => {
              if (event.key !== "Enter" || typed.trim() === "") return;
              event.preventDefault();
              addTyped();
            }}
            placeholder={`sara, team@${domain}`}
            spellCheck={false}
            value={typed}
          />
          <RoleSelect
            disabled={isSaving}
            label="Role for new people"
            onChange={setNewRole}
            role={newRole}
          />
          <Button
            disabled={isSaving || typed.trim() === ""}
            onClick={addTyped}
            type="button"
            variant="outline"
          >
            Add
          </Button>
        </div>
      </div>
      <ArtifactAccessList
        disabled={isSaving}
        edits={edits}
        onEdit={edit}
        sharing={sharing}
      />
      <OrganizationAccess
        disabled={isSaving}
        edits={edits}
        onEdit={edit}
        sharing={sharing}
      />
      <AccessOpenedOutside
        disabled={isSaving}
        edits={edits}
        onEdit={edit}
        sharing={sharing}
      />
      <p className="text-muted-foreground text-sm">
        This is the file&rsquo;s sharing in Google Drive. Nobody is notified, so
        send them the link. Editors can change the file and share it with
        others.
      </p>
      {problem !== undefined || hasDroppedEdits ? (
        <div
          className="text-destructive grid gap-1.5 text-sm wrap-anywhere"
          role="alert"
        >
          {problem === undefined ? null : <p>{problem}</p>}
          {hasDroppedEdits ? <p>{EDITS_DROPPED}</p> : null}
        </div>
      ) : null}
      <DialogFooter>
        <Button
          disabled={isSaving}
          onClick={onClose}
          type="button"
          variant="outline"
        >
          Cancel
        </Button>
        <Button disabled={isSaving} type="submit">
          {isSaving ? "Saving…" : "Save"}
        </Button>
      </DialogFooter>
    </form>
  );
}

function OrganizationAccess({
  disabled,
  edits,
  onEdit,
  sharing,
}: Readonly<{
  disabled: boolean;
  edits: SharingEdits;
  onEdit: (edits: SharingEdits) => void;
  sharing: PageSharing;
}>) {
  const { organization, organizationRole } = applyEdits(sharing, edits);
  const note = organization ? describeLimits(organization) : "";
  return (
    <div className="grid gap-1.5">
      <div className="flex min-h-9 flex-wrap items-end justify-between gap-2">
        <RadioGroup
          aria-label="General access"
          disabled={disabled || organization?.comesFromFolder}
          onValueChange={(value) =>
            onEdit(
              value === "organization"
                ? openToOrganization(sharing, edits)
                : closeToOrganization(sharing, edits),
            )
          }
          value={organizationRole ? "organization" : "listed"}
        >
          <Label className="py-1">
            <RadioGroupItem value="listed" />
            Only the people and groups listed
          </Label>
          <Label className="py-1">
            <RadioGroupItem value="organization" />
            Everyone at Sarj
          </Label>
        </RadioGroup>
        {organizationRole ? (
          <AccessRole
            access={
              organization ?? { canChangeRole: true, role: organizationRole }
            }
            disabled={disabled}
            label="Role for everyone at Sarj"
            onChange={(role) =>
              onEdit(changeOrganizationRole(sharing, edits, role))
            }
          />
        ) : null}
      </div>
      {note ? <p className="text-muted-foreground text-xs">{note}</p> : null}
    </div>
  );
}
