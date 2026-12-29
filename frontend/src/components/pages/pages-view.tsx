"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { ArtifactGlyph } from "@/components/pages/artifact-glyph";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useDocumentIntent } from "@/components/wiki-sidebar/use-document-intent";
import {
  describeAccess,
  EVERY_PAGE,
  filterPages,
  type PageFilter,
} from "@/lib/page-list";
import { relativeTime } from "@/lib/relative-time";
import { cn } from "@/lib/utils";
import type { VisiblePage, VisiblePages } from "@/types/wiki";

const NO_PAGES: readonly VisiblePage[] = [];
const SKELETON_ROWS = ["w-1/2", "w-2/3", "w-2/5", "w-3/5"] as const;
const SCOPES = [
  { label: "All", scope: "all" },
  { label: "Mine", scope: "mine" },
  { label: "Shared with me", scope: "shared" },
] as const;

export type PageListState =
  | { kind: "loading" }
  | { kind: "failed"; onRetry: () => void }
  | { kind: "loaded"; listed: VisiblePages };

export function PagesView({ list }: Readonly<{ list: PageListState }>) {
  const [filter, setFilter] = useState<PageFilter>(EVERY_PAGE);
  const router = useRouter();
  const pages = list.kind === "loaded" ? list.listed.pages : NO_PAGES;
  const matching = filterPages(pages, filter);
  const surprise = () => {
    const page = matching[Math.floor(Math.random() * matching.length)];
    if (page) router.push(pageHref(page));
  };
  return (
    <div className="h-full overflow-y-auto">
      <section
        aria-labelledby="artifacts-heading"
        className="mx-auto w-full max-w-4xl px-4 py-10 sm:px-8 md:py-16"
      >
        <h1
          className="text-primary font-(family-name:--font-geist-pixel-square) text-5xl leading-none sm:text-6xl"
          id="artifacts-heading"
        >
          Artifacts
        </h1>
        <p className="text-muted-foreground mt-4 text-sm">
          The wiki shares these only with people at Sarj, never the public.
        </p>
        <ArtifactFilters
          disabled={pages.length === 0}
          filter={filter}
          matchingCount={matching.length}
          onChange={setFilter}
          onSurprise={surprise}
          totalCount={pages.length}
        />
        <div aria-busy={list.kind === "loading"} className="mt-8">
          {list.kind === "loading" ? (
            <ArtifactsSkeleton />
          ) : list.kind === "failed" ? (
            <Message
              action="Try again"
              onAction={list.onRetry}
              title="The list of artifacts could not be loaded."
            />
          ) : pages.length === 0 ? (
            <Message
              detail="Artifacts your agent publishes, and artifacts people share with you, show up here."
              title="No artifacts yet"
            />
          ) : matching.length === 0 ? (
            <Message
              action="Show every artifact"
              onAction={() => setFilter(EVERY_PAGE)}
              title="No artifact matches that."
            />
          ) : (
            <ul>
              {matching.map((page) => (
                <ArtifactRow key={page.id} page={page} />
              ))}
            </ul>
          )}
        </div>
        {list.kind === "loaded" && list.listed.leavesOutOlderPages ? (
          <p className="text-muted-foreground mt-6 text-xs">
            Only the newest artifacts are listed. Older ones still open from
            their links.
          </p>
        ) : null}
      </section>
    </div>
  );
}

function ArtifactFilters({
  disabled,
  filter,
  matchingCount,
  onChange,
  onSurprise,
  totalCount,
}: Readonly<{
  disabled: boolean;
  filter: PageFilter;
  matchingCount: number;
  onChange: (filter: PageFilter) => void;
  onSurprise: () => void;
  totalCount: number;
}>) {
  return (
    <div className="mt-8 font-mono">
      <div className="relative">
        <span
          aria-hidden
          className="bg-primary pointer-events-none absolute top-1/2 h-5 w-2.5 -translate-y-1/2"
        />
        <Input
          aria-label="Search artifacts by title or person"
          className="border-foreground/70 h-12 rounded-none border-0 border-b bg-transparent ps-6 pe-24 shadow-none md:text-base dark:bg-transparent"
          disabled={disabled}
          onChange={(event) =>
            onChange({ ...filter, search: event.target.value })
          }
          placeholder="find by title or person"
          type="search"
          value={filter.search}
        />
        <span
          className="text-muted-foreground pointer-events-none absolute end-0 top-1/2 -translate-y-1/2 text-sm tabular-nums"
          role="status"
        >
          {disabled ? null : `${matchingCount} of ${totalCount}`}
        </span>
      </div>
      <div className="mt-3 flex flex-wrap items-center justify-between gap-x-5">
        <div
          aria-label="Which artifacts to show"
          className="flex gap-5"
          role="group"
        >
          {SCOPES.map(({ label, scope }) => (
            <Button
              aria-pressed={filter.scope === scope}
              className="text-muted-foreground aria-pressed:text-foreground group/scope px-0 font-normal lowercase"
              disabled={disabled}
              key={scope}
              onClick={() => onChange({ ...filter, scope })}
              size="sm"
              variant="link"
            >
              <span
                aria-hidden
                className="group-aria-pressed/scope:border-primary group-aria-pressed/scope:bg-primary size-2 border border-current"
              />
              {label}
            </Button>
          ))}
        </div>
        <Button
          className="text-muted-foreground px-0 font-normal lowercase underline decoration-dotted"
          disabled={matchingCount === 0}
          onClick={onSurprise}
          size="sm"
          variant="link"
        >
          Surprise me
        </Button>
      </div>
    </div>
  );
}

function ArtifactRow({ page }: Readonly<{ page: VisiblePage }>) {
  const intent = useDocumentIntent({ disabled: false, fileId: page.id });
  const access = describeAccess(page);
  return (
    <li className="group/artifact hover:bg-sidebar-accent hover:text-sidebar-accent-foreground relative -mx-3 flex items-center gap-4 px-3 py-3">
      <ArtifactGlyph seed={page.id} />
      <div className="min-w-0 flex-1">
        <Link
          {...intent}
          className="focus-visible:after:ring-ring line-clamp-2 font-semibold wrap-break-word outline-none after:absolute after:inset-0 focus-visible:after:ring-2 focus-visible:after:ring-inset"
          href={pageHref(page)}
          prefetch={false}
          title={page.title}
        >
          {page.title}
        </Link>
        <p className="text-muted-foreground mt-0.5 truncate font-mono text-xs lowercase group-hover/artifact:text-white/75">
          <span className="relative" title={page.owner.email}>
            {page.owner.name}
          </span>
          {" / "}
          <span className="relative" title={access.detail}>
            {access.summary}
          </span>
        </p>
      </div>
      <span className="text-muted-foreground shrink-0 font-mono text-xs tabular-nums group-hover/artifact:text-white/75">
        {relativeTime(page.modifiedTime)}
      </span>
    </li>
  );
}

function ArtifactsSkeleton() {
  return (
    <>
      <p className="sr-only" role="status">
        Loading artifacts…
      </p>
      <div aria-hidden="true">
        {SKELETON_ROWS.map((width) => (
          <div className="flex items-center gap-4 py-3" key={width}>
            <span className="bg-foreground/10 size-10 shrink-0" />
            <span className={cn("bg-foreground/10 h-4", width)} />
          </div>
        ))}
      </div>
    </>
  );
}

function Message({
  action,
  detail,
  onAction,
  title,
}: Readonly<{
  action?: string;
  detail?: string;
  onAction?: () => void;
  title: string;
}>) {
  return (
    <div className="flex flex-col items-start py-6">
      <ArtifactGlyph className="size-14" seed="nobody-home" />
      <p className="text-foreground mt-4 font-semibold">{title}</p>
      {detail ? (
        <p className="text-muted-foreground mt-1 max-w-sm text-sm">{detail}</p>
      ) : null}
      {action ? (
        <Button className="mt-4" onClick={onAction} size="sm" variant="outline">
          {action}
        </Button>
      ) : null}
    </div>
  );
}

function pageHref(page: VisiblePage): `/d/${string}` {
  return `/d/${encodeURIComponent(page.id)}`;
}
