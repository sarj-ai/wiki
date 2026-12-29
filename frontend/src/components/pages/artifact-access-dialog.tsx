"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Textarea } from "@/components/ui/textarea";
import { useCurrentUser } from "@/hooks/use-current-user";
import { useSetPageAudience } from "@/hooks/use-page-mutations";
import { useLatestOwnPage } from "@/hooks/use-wiki-tree";
import { openUrlFor } from "@/lib/file-urls";
import {
  AccessChangedError,
  type AudienceForm,
  type AudienceKind,
  describeAudienceFailure,
  describeFailure,
  losesAccessOnSave,
  readAudienceForm,
  toAudienceForm,
} from "@/lib/page-audience";
import { MIME_HTML, type PageAccess } from "@/types/wiki";

type SetPageAudience = ReturnType<typeof useSetPageAudience>;

const CHOICES: readonly { kind: AudienceKind; label: string }[] = [
  { kind: "only_me", label: "Only me" },
  { kind: "named", label: "People and groups I choose" },
  { kind: "organization", label: "Everyone at Sarj" },
];

export function ArtifactAccessDialog({
  onOpenChange,
  open,
  page,
}: Readonly<{
  onOpenChange: (open: boolean) => void;
  open: boolean;
  page: { id: string; title: string };
}>) {
  const setAudience = useSetPageAudience(page.id);
  return (
    <Dialog
      onOpenChange={(next) => {
        if (!setAudience.isPending) onOpenChange(next);
      }}
      open={open}
    >
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Who can open this artifact?</DialogTitle>
          <DialogDescription className="line-clamp-2 wrap-anywhere">
            {page.title}
          </DialogDescription>
        </DialogHeader>
        <CurrentAccess
          onClose={() => onOpenChange(false)}
          pageId={page.id}
          setAudience={setAudience}
        />
      </DialogContent>
    </Dialog>
  );
}

function CurrentAccess({
  onClose,
  pageId,
  setAudience,
}: Readonly<{
  onClose: () => void;
  pageId: string;
  setAudience: SetPageAudience;
}>) {
  const user = useCurrentUser();
  const page = useLatestOwnPage(pageId);
  const domain = user.data?.email.split("@")[1];
  const [access, setAccess] = useState<PageAccess>();
  if (!access && page.isFetchedAfterMount && page.isSuccess)
    setAccess(page.data.access);
  if (access && !access.canBeChanged)
    return <SharedInGoogleDrive pageId={pageId} />;
  if (access && domain !== undefined)
    return (
      <AccessForm
        access={access}
        domain={domain}
        onAccessChanged={setAccess}
        onClose={onClose}
        setAudience={setAudience}
      />
    );
  if (page.isFetching || user.isFetching)
    return (
      <p className="text-muted-foreground text-sm" role="status">
        Checking who can open it now…
      </p>
    );
  return (
    <p className="text-destructive text-sm" role="alert">
      {describeFailure(
        page.error ?? user.error,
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

function AccessForm({
  access,
  domain,
  onAccessChanged,
  onClose,
  setAudience,
}: Readonly<{
  access: PageAccess;
  domain: string;
  onAccessChanged: (access: PageAccess) => void;
  onClose: () => void;
  setAudience: SetPageAudience;
}>) {
  const [form, setForm] = useState(() => toAudienceForm(access, domain));
  const [problem, setProblem] = useState<string>();
  const change = (changes: Partial<AudienceForm>) => {
    setForm((current) => ({ ...current, ...changes }));
    setProblem(undefined);
  };
  const explain = (error: Error) => {
    if (error instanceof AccessChangedError) onAccessChanged(error.accessNow);
    setProblem(describeAudienceFailure(error));
  };
  const save = () => {
    const read = readAudienceForm(form, domain);
    if ("problem" in read) {
      setProblem(read.problem);
      return;
    }
    setProblem(undefined);
    setAudience.mutate(
      { audience: read.audience, replaces: access },
      {
        onError: explain,
        onSuccess: () => {
          toast.success("Access updated");
          onClose();
        },
      },
    );
  };
  return (
    <form
      className="grid gap-5"
      onSubmit={(event) => {
        event.preventDefault();
        save();
      }}
    >
      <RadioGroup
        aria-label="Who can open this artifact"
        disabled={setAudience.isPending}
        onValueChange={(value) => {
          const choice = CHOICES.find(({ kind }) => kind === value);
          if (choice) change({ kind: choice.kind });
        }}
        value={form.kind}
      >
        {CHOICES.map(({ kind, label }) => (
          <Label className="py-1" key={kind}>
            <RadioGroupItem value={kind} />
            {label}
          </Label>
        ))}
      </RadioGroup>
      {form.kind === "named" ? (
        <div className="grid gap-4">
          <AddressField
            disabled={setAudience.isPending}
            id="artifact-people"
            label="People"
            onChange={(people) => change({ people })}
            placeholder={`sara@${domain}, omar@${domain}`}
            value={form.people}
          />
          <AddressField
            disabled={setAudience.isPending}
            id="artifact-groups"
            label="Google Groups"
            onChange={(groups) => change({ groups })}
            placeholder={`team@${domain}`}
            value={form.groups}
          />
        </div>
      ) : null}
      {form.kind === "only_me" ? null : (
        <Label>
          <Checkbox
            checked={form.allowsComments}
            disabled={setAudience.isPending}
            onCheckedChange={(checked) =>
              change({ allowsComments: checked === true })
            }
          />
          They can comment in Google Drive
        </Label>
      )}
      <p className="text-muted-foreground text-sm">
        {form.kind === "only_me"
          ? "Anyone else who has the link will see that it was not found."
          : "Nobody is notified, so send them the link. It is never public."}
      </p>
      {losesAccessOnSave(access, domain) ? (
        <p className="bg-muted rounded-md p-3 text-sm">
          Some access was set in Google Drive. Saving replaces it with what you
          choose here.
        </p>
      ) : null}
      {problem === undefined ? null : (
        <p className="text-destructive text-sm wrap-anywhere" role="alert">
          {problem}
        </p>
      )}
      <DialogFooter>
        <Button
          disabled={setAudience.isPending}
          onClick={onClose}
          type="button"
          variant="outline"
        >
          Cancel
        </Button>
        <Button disabled={setAudience.isPending} type="submit">
          {setAudience.isPending ? "Saving…" : "Save"}
        </Button>
      </DialogFooter>
    </form>
  );
}

function AddressField({
  disabled,
  id,
  label,
  onChange,
  placeholder,
  value,
}: Readonly<{
  disabled: boolean;
  id: string;
  label: string;
  onChange: (value: string) => void;
  placeholder: string;
  value: string;
}>) {
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Textarea
        autoCapitalize="none"
        className="min-h-16"
        disabled={disabled}
        id={id}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        rows={2}
        spellCheck={false}
        value={value}
      />
    </div>
  );
}
