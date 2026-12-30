"use client";

import {
  ChevronDown,
  ChevronUp,
  ExternalLink,
  FileText,
  Terminal,
  X,
} from "lucide-react";
import { useState } from "react";

import { InstallMenu } from "@/components/skills/install-menu";
import { SkillsMessage } from "@/components/skills/skills-message";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetClose,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { useSkill } from "@/hooks/use-skills";
import type { Skill, SkillCatalog } from "@/types/wiki";

export function SkillSheet({
  catalog,
  onClose,
  onNext,
  onPrevious,
  skill,
}: Readonly<{
  catalog: SkillCatalog;
  onClose: () => void;
  onNext: (() => void) | undefined;
  onPrevious: (() => void) | undefined;
  skill: Skill | undefined;
}>) {
  return (
    <Sheet
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      open={skill !== undefined}
    >
      <SheetContent
        className="bg-card w-full gap-0 sm:max-w-5xl"
        showCloseButton={false}
      >
        {skill ? (
          <>
            <SheetHeader className="flex-row flex-wrap items-start justify-between gap-4 border-b">
              <div className="flex min-w-0 flex-col gap-0.5">
                <SheetTitle>{skill.name}</SheetTitle>
                <SheetDescription>
                  {skill.team} · {skill.owner ?? "No owner yet"}
                </SheetDescription>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <Button asChild className="bg-card" variant="outline">
                  <a href={skill.sourceUrl} rel="noreferrer" target="_blank">
                    <ExternalLink />
                    GitHub
                  </a>
                </Button>
                <InstallMenu catalog={catalog} skill={skill}>
                  <Button>
                    <Terminal />
                    Install
                  </Button>
                </InstallMenu>
                <Button
                  aria-label="Previous skill"
                  className="bg-card"
                  disabled={!onPrevious}
                  onClick={onPrevious}
                  size="icon"
                  variant="outline"
                >
                  <ChevronUp />
                </Button>
                <Button
                  aria-label="Next skill"
                  className="bg-card"
                  disabled={!onNext}
                  onClick={onNext}
                  size="icon"
                  variant="outline"
                >
                  <ChevronDown />
                </Button>
                <SheetClose asChild>
                  <Button aria-label="Close" size="icon" variant="ghost">
                    <X />
                  </Button>
                </SheetClose>
              </div>
            </SheetHeader>
            <div
              className="min-h-0 flex-1 overflow-y-auto p-6"
              key={skill.name}
            >
              <SkillFiles name={skill.name} />
            </div>
          </>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}

function SkillFiles({ name }: Readonly<{ name: string }>) {
  const query = useSkill(name);
  const [chosen, setChosen] = useState("SKILL.md");
  if (query.isError && !query.isFetching)
    return (
      <SkillsMessage
        action="Try again"
        onAction={() => {
          void query
            .refetch()
            .catch(() => console.warn("Skill retry could not finish"));
        }}
        title={`Could not load ${name}`}
      />
    );
  if (!query.data)
    return (
      <div className="flex flex-col gap-3">
        <span className="sr-only" role="status">
          Loading {name}…
        </span>
        <Skeleton className="h-4 w-1/2" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-3/4" />
      </div>
    );
  const { cover, files } = query.data;
  const text = files.find((file) => file.path === chosen)?.text;
  return (
    <div className="flex flex-col gap-6">
      {cover ? (
        <img
          alt={`What ${name} does`}
          className="aspect-video w-full max-w-2xl self-center rounded-2xl border object-cover object-left-top"
          src={cover}
        />
      ) : null}
      <div className="flex flex-col items-start gap-6 md:flex-row">
        {files.length > 1 ? (
          <nav
            aria-label="Files"
            className="flex w-full shrink-0 flex-col gap-0.5 md:sticky md:top-0 md:w-52"
          >
            {files.map(({ path }) => (
              <Button
                aria-current={path === chosen ? "true" : undefined}
                className="aria-[current=true]:bg-muted w-full justify-start"
                key={path}
                onClick={() => setChosen(path)}
                title={path}
                variant="ghost"
              >
                <FileText />
                <span className="truncate">{path}</span>
              </Button>
            ))}
          </nav>
        ) : null}
        {text == null ? (
          <p className="text-muted-foreground text-sm">
            This file is not text. Open it on GitHub.
          </p>
        ) : (
          <pre className="min-w-0 flex-1 font-mono text-xs leading-relaxed wrap-anywhere whitespace-pre-wrap">
            {text}
          </pre>
        )}
      </div>
    </div>
  );
}
