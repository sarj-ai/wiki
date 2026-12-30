"use client";

import { ExternalLink, Folder, FolderUp } from "lucide-react";
import { useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useCurrentUser } from "@/hooks/use-current-user";
import { useProposeSkill } from "@/hooks/use-skills";
import { ApiError } from "@/lib/api-error";
import {
  filesFromDrop,
  filesFromInput,
  type PickedFile,
  readSkillFolder,
  type SkillFolder,
} from "@/lib/skill-folder";
import { cn } from "@/lib/utils";
import type { ProposedSkill } from "@/types/wiki";

const NEW_TEAM = "new team";
const TEAM_NAME = /^[A-Za-z][A-Za-z0-9 ]*$/u;

export function AddSkillDialog({
  onOpenChange,
  open,
  teams,
}: Readonly<{
  onOpenChange: (open: boolean) => void;
  open: boolean;
  teams: readonly string[];
}>) {
  return (
    <Dialog onOpenChange={onOpenChange} open={open}>
      <DialogContent className="bg-card sm:max-w-md">
        <AddSkill teams={teams} />
      </DialogContent>
    </Dialog>
  );
}

function AddSkill({ teams }: Readonly<{ teams: readonly string[] }>) {
  const [sent, setSent] = useState<null | ProposedSkill>(null);
  if (sent === null) return <AddSkillForm onSent={setSent} teams={teams} />;
  return (
    <>
      <DialogHeader>
        <DialogTitle>{sent.name} is waiting for review</DialogTitle>
        <DialogDescription>
          It joins the list once someone approves it.
        </DialogDescription>
      </DialogHeader>
      <DialogFooter>
        <DialogClose asChild>
          <Button className="bg-card" variant="outline">
            Close
          </Button>
        </DialogClose>
        <Button asChild>
          <a href={sent.pullRequestUrl} rel="noreferrer" target="_blank">
            <ExternalLink />
            Open pull request
          </a>
        </Button>
      </DialogFooter>
    </>
  );
}

function AddSkillForm({
  onSent,
  teams,
}: Readonly<{
  onSent: (sent: ProposedSkill) => void;
  teams: readonly string[];
}>) {
  const user = useCurrentUser().data;
  const propose = useProposeSkill();
  const [folder, setFolder] = useState<null | SkillFolder>(null);
  const [problem, setProblem] = useState<null | string>(null);
  const [owner, setOwner] = useState(user?.displayName ?? "");
  const [team, setTeam] = useState("");
  const [newTeam, setNewTeam] = useState("");
  const ownerId = useId();
  const teamId = useId();
  const newTeamId = useId();

  const teamName = (team === NEW_TEAM ? newTeam : team).trim();
  const ready =
    folder !== null && owner.trim() !== "" && TEAM_NAME.test(teamName);

  const pick = async (picking: Promise<PickedFile[]>) => {
    setProblem(null);
    setFolder(null);
    try {
      const read = await readSkillFolder(await picking);
      if (read.ok) setFolder(read.folder);
      else setProblem(read.problem);
    } catch {
      setProblem("This folder could not be read. Try choosing it again.");
    }
  };
  const send = () => {
    if (folder === null) return;
    setProblem(null);
    propose.mutate(
      { files: folder.files, owner: owner.trim(), team: teamName },
      {
        onError: (error) => setProblem(problemOf(error)),
        onSuccess: onSent,
      },
    );
  };

  return (
    <form
      className="contents"
      onSubmit={(event) => {
        event.preventDefault();
        if (ready && !propose.isPending) send();
      }}
    >
      <DialogHeader>
        <DialogTitle>Add a skill</DialogTitle>
        <DialogDescription>
          Someone reviews it, then everyone at Sarj can install it.
        </DialogDescription>
      </DialogHeader>
      <div className="flex min-w-0 flex-col gap-2">
        <FolderDrop
          folder={folder}
          onPick={(picking) => {
            void pick(picking).catch(() =>
              console.warn("Skill folder could not be read"),
            );
          }}
        />
        {folder ? null : (
          <p className="text-muted-foreground text-xs">
            Skills usually live in ~/.claude/skills. On a Mac, press ⌘ ⇧ . to
            show hidden folders.
          </p>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor={ownerId}>Owner</Label>
        <Input
          id={ownerId}
          maxLength={60}
          onChange={(event) => setOwner(event.target.value)}
          placeholder="Who keeps it up to date"
          value={owner}
        />
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor={teamId}>Team</Label>
        <Select onValueChange={setTeam} value={team}>
          <SelectTrigger className="w-full" id={teamId}>
            <SelectValue placeholder="Choose a team" />
          </SelectTrigger>
          <SelectContent>
            {teams.map((name) => (
              <SelectItem key={name} value={name}>
                {name}
              </SelectItem>
            ))}
            <SelectItem value={NEW_TEAM}>Another team</SelectItem>
          </SelectContent>
        </Select>
      </div>
      {team === NEW_TEAM ? (
        <div className="flex flex-col gap-2">
          <Label htmlFor={newTeamId}>Team name</Label>
          <Input
            id={newTeamId}
            maxLength={40}
            onChange={(event) => setNewTeam(event.target.value)}
            placeholder="Design"
            value={newTeam}
          />
        </div>
      ) : null}
      {problem === null ? null : (
        <p className="text-destructive text-sm" role="alert">
          {problem}
        </p>
      )}
      <DialogFooter>
        <DialogClose asChild>
          <Button className="bg-card" variant="outline">
            Cancel
          </Button>
        </DialogClose>
        <Button disabled={!ready || propose.isPending} type="submit">
          {propose.isPending ? "Sending…" : "Send for review"}
        </Button>
      </DialogFooter>
    </form>
  );
}

function FolderDrop({
  folder,
  onPick,
}: Readonly<{
  folder: null | SkillFolder;
  onPick: (picking: Promise<PickedFile[]>) => void;
}>) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  return (
    <div
      className={cn(
        "flex min-h-44 flex-col items-center justify-center gap-4 rounded-lg border border-dashed p-6 text-center transition-colors duration-150 motion-reduce:transition-none",
        over && "border-primary bg-secondary",
      )}
      onDragLeave={() => setOver(false)}
      onDragOver={(event) => {
        event.preventDefault();
        setOver(true);
      }}
      onDrop={(event) => {
        event.preventDefault();
        setOver(false);
        const entry = event.dataTransfer.items[0]?.webkitGetAsEntry() ?? null;
        onPick(filesFromDrop(entry));
      }}
    >
      {folder ? (
        <div className="flex max-w-full min-w-0 flex-col items-center gap-1">
          <Folder aria-hidden className="text-muted-foreground size-5" />
          <p className="max-w-full truncate text-sm font-medium">
            {folder.name}
          </p>
          <p className="text-muted-foreground text-xs">
            {folder.files.length === 1
              ? "1 file"
              : `${folder.files.length} files`}
            {folder.leftOut > 0 ? `, ${folder.leftOut} left out` : null}
          </p>
        </div>
      ) : (
        <p className="text-sm font-medium">Drop the skill folder here</p>
      )}
      <Button
        className="bg-card"
        onClick={() => input.current?.click()}
        size="sm"
        type="button"
        variant="outline"
      >
        <FolderUp />
        {folder ? "Choose another" : "Choose folder"}
      </Button>
      <input
        aria-label="Skill folder"
        className="hidden"
        onChange={(event) => {
          const { files } = event.target;
          if (files && files.length > 0)
            onPick(Promise.resolve(filesFromInput(files)));
          event.target.value = "";
        }}
        ref={input}
        type="file"
        webkitdirectory=""
      />
    </div>
  );
}

function problemOf(error: Error): string {
  switch (error instanceof ApiError ? error.status : 0) {
    case 400:
    case 422:
      return "This folder has a file that is not allowed. Check the file names and SKILL.md.";
    case 409:
      return "A skill with this name is already shared or waiting for review.";
    case 503:
      return "The Wiki is not connected to the skills yet.";
    default:
      return "The skill could not be sent. Try again.";
  }
}
