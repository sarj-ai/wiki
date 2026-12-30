"use client";

import { FolderUp, Search, Terminal } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import { AddSkillDialog } from "@/components/skills/add-skill-dialog";
import { InstallMenu } from "@/components/skills/install-menu";
import {
  SkillPreview,
  useSkillPreview,
} from "@/components/skills/skill-preview";
import { SkillSheet } from "@/components/skills/skill-sheet";
import { SkillsMessage } from "@/components/skills/skills-message";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useSkills } from "@/hooks/use-skills";
import { ApiError } from "@/lib/api-error";
import type { Skill, SkillCatalog } from "@/types/wiki";

const EVERY_TEAM = "all";
const NO_SKILLS: readonly Skill[] = [];
const LOADING_ROWS = ["first", "second", "third", "fourth"] as const;
const DAY = new Intl.DateTimeFormat("en-GB", { dateStyle: "medium" });

export function SkillsView() {
  const router = useRouter();
  const openName = useSearchParams().get("skill");
  const query = useSkills();
  const [term, setTerm] = useState("");
  const [team, setTeam] = useState(EVERY_TEAM);
  const [adding, setAdding] = useState(false);

  const skills = query.data?.skills ?? NO_SKILLS;
  const teams = [...new Set(skills.map((skill) => skill.team))].toSorted();
  const rows = skills.filter(
    (skill) =>
      (team === EVERY_TEAM || skill.team === team) && matches(skill, term),
  );
  const open = skills.find((skill) => skill.name === openName);
  const at = rows.findIndex((skill) => skill.name === openName);
  const before = rows.find((_skill, position) => position === at - 1);
  const after = rows.find(
    (_skill, position) => at !== -1 && position === at + 1,
  );
  const show = (name: null | string) =>
    router.replace(name === null ? "/skills" : `/skills?skill=${name}`, {
      scroll: false,
    });

  return (
    <div className="h-full overflow-y-auto">
      <section
        aria-labelledby="skills-heading"
        className="mx-auto flex w-full max-w-6xl flex-col gap-6 px-4 py-8 sm:px-8"
      >
        <h1 className="text-2xl font-semibold" id="skills-heading">
          Skills
        </h1>
        <div className="flex flex-col gap-4">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-48 flex-1">
              <Search
                aria-hidden
                className="text-muted-foreground pointer-events-none absolute start-3 top-1/2 size-4 -translate-y-1/2"
              />
              <Input
                aria-label="Search skills"
                className="bg-card ps-9"
                onChange={(event) => setTerm(event.target.value)}
                placeholder="Search by skill or person"
                type="search"
                value={term}
              />
            </div>
            <Select onValueChange={setTeam} value={team}>
              <SelectTrigger aria-label="Team" className="bg-card w-40">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={EVERY_TEAM}>All teams</SelectItem>
                {teams.map((name) => (
                  <SelectItem key={name} value={name}>
                    {name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button onClick={() => setAdding(true)}>
              <FolderUp />
              Add skill
            </Button>
          </div>
          <div
            aria-busy={query.isPending}
            className="bg-card overflow-x-auto rounded-lg border"
          >
            <SkillsBody
              onShowAll={() => {
                setTerm("");
                setTeam(EVERY_TEAM);
              }}
              query={query}
              rows={rows}
            />
          </div>
        </div>
      </section>
      {query.data ? (
        <SkillSheet
          catalog={query.data}
          onClose={() => show(null)}
          onNext={after ? () => show(after.name) : undefined}
          onPrevious={before ? () => show(before.name) : undefined}
          skill={open}
        />
      ) : null}
      <AddSkillDialog onOpenChange={setAdding} open={adding} teams={teams} />
    </div>
  );
}

function SkillsBody({
  onShowAll,
  query,
  rows,
}: Readonly<{
  onShowAll: () => void;
  query: ReturnType<typeof useSkills>;
  rows: readonly Skill[];
}>) {
  if (query.data) {
    if (rows.length > 0)
      return <SkillsTable catalog={query.data} rows={rows} />;
    if (query.data.skills.length === 0)
      return <SkillsMessage title="No skills yet" />;
    return (
      <SkillsMessage
        action="Show all skills"
        onAction={onShowAll}
        title="No skills match"
      />
    );
  }
  if (query.isFetching || !query.isError) return <LoadingRows />;
  return (
    <SkillsMessage
      action="Try again"
      onAction={() => {
        void query
          .refetch()
          .catch(() => console.warn("Skills retry could not finish"));
      }}
      title={
        query.error instanceof ApiError && query.error.status === 503
          ? "The Wiki is not connected to the skills yet"
          : "Could not load the skills"
      }
    />
  );
}

function SkillsTable({
  catalog,
  rows,
}: Readonly<{ catalog: SkillCatalog; rows: readonly Skill[] }>) {
  const preview = useSkillPreview();
  return (
    <>
      <Table className="min-w-3xl table-fixed">
        <TableHeader className="bg-muted/50">
          <TableRow>
            <TableHead className="text-foreground w-52 font-semibold">
              Skill
            </TableHead>
            <TableHead className="text-foreground font-semibold">
              What it does
            </TableHead>
            <TableHead className="text-foreground w-32 font-semibold">
              Team
            </TableHead>
            <TableHead className="text-foreground w-36 font-semibold">
              Owner
            </TableHead>
            <TableHead className="text-foreground w-32 font-semibold">
              Updated
            </TableHead>
            <TableHead className="w-16">
              <span className="sr-only">Install</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody onPointerLeave={preview.leave}>
          {rows.map((skill) => (
            <TableRow
              className="hover:bg-muted/50 relative"
              key={skill.name}
              onClick={preview.leave}
              onPointerMove={(event) => {
                if (event.pointerType !== "mouse") return;
                preview.follow(event.clientX, event.clientY);
                preview.point(skill);
              }}
            >
              <TableCell className="truncate py-1.5 font-medium">
                <Link
                  className="focus-visible:after:ring-ring outline-none after:absolute after:inset-0 focus-visible:after:ring-2 focus-visible:after:ring-inset"
                  href={`/skills?skill=${skill.name}`}
                  prefetch={false}
                  scroll={false}
                >
                  {skill.name}
                </Link>
              </TableCell>
              <TableCell
                className="text-muted-foreground truncate py-1.5"
                title={skill.description}
              >
                {skill.description}
              </TableCell>
              <TableCell className="truncate py-1.5">{skill.team}</TableCell>
              <TableCell className="truncate py-1.5">
                {skill.owner ?? (
                  <span className="text-muted-foreground">—</span>
                )}
              </TableCell>
              <TableCell className="text-muted-foreground py-1.5 tabular-nums">
                {skill.updatedAt ? DAY.format(new Date(skill.updatedAt)) : "—"}
              </TableCell>
              <TableCell
                className="relative z-10 py-1.5 text-end"
                onPointerMove={(event) => {
                  event.stopPropagation();
                  preview.leave();
                }}
              >
                <InstallMenu catalog={catalog} skill={skill}>
                  <Button
                    aria-label={`Install ${skill.name}`}
                    size="icon-sm"
                    title="Copy install command"
                    variant="ghost"
                  >
                    <Terminal />
                  </Button>
                </InstallMenu>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <SkillPreview frame={preview.frame} name={preview.pointed} />
    </>
  );
}

function LoadingRows() {
  return (
    <div className="flex flex-col gap-6 p-4">
      <span className="sr-only" role="status">
        Loading skills…
      </span>
      {LOADING_ROWS.map((row) => (
        <Skeleton className="h-4 w-full" key={row} />
      ))}
    </div>
  );
}

function matches(skill: Skill, term: string): boolean {
  return `${skill.name} ${skill.description} ${skill.owner ?? ""}`
    .toLowerCase()
    .includes(term.trim().toLowerCase());
}
