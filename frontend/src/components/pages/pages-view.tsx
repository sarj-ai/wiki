"use client";

import { Search, Shuffle } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useId, useState } from "react";

import { PixelCritter } from "@/components/pages/pixel-critter";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useDocumentIntent } from "@/components/wiki-sidebar/use-document-intent";
import {
  describeAccess,
  EVERY_PAGE,
  filterPages,
  type PageFilter,
  PageScopeSchema,
  pageOwners,
} from "@/lib/page-list";
import { relativeTime } from "@/lib/relative-time";
import { cn } from "@/lib/utils";
import type { PageOwner, VisiblePage, VisiblePages } from "@/types/wiki";

const ANYONE = "anyone";
const NO_PAGES: readonly VisiblePage[] = [];
const SKELETON_ROWS = ["w-1/2", "w-2/3", "w-2/5", "w-3/5"] as const;

export type PageListState =
  | { kind: "loading" }
  | { kind: "failed"; onRetry: () => void }
  | { kind: "loaded"; listed: VisiblePages };

export function PagesView({ list }: Readonly<{ list: PageListState }>) {
  const [filter, setFilter] = useState<PageFilter>(EVERY_PAGE);
  const router = useRouter();
  const pages = list.kind === "loaded" ? list.listed.pages : NO_PAGES;
  const owners = pageOwners(pages);
  const matching = filterPages(pages, filter);
  const surprise = () => {
    const page = matching[Math.floor(Math.random() * matching.length)];
    if (page) router.push(pageHref(page));
  };
  return (
    <div className="h-full overflow-y-auto">
      <section
        aria-labelledby="pages-heading"
        className="mx-auto w-full max-w-5xl px-4 py-8 sm:px-8 md:py-12"
      >
        <div className="flex items-center justify-between gap-3">
          <h1
            className="text-foreground text-2xl font-semibold tracking-tight"
            id="pages-heading"
          >
            Artifacts
          </h1>
          <Button
            disabled={matching.length === 0}
            onClick={surprise}
            size="sm"
            variant="outline"
          >
            <Shuffle aria-hidden className="size-4" />
            Surprise me
          </Button>
        </div>
        <PageFilters
          disabled={pages.length === 0}
          filter={filter}
          onChange={setFilter}
          owners={owners}
        />
        <div
          aria-busy={list.kind === "loading"}
          className="bg-card @container mt-4 overflow-hidden rounded-xl border shadow-xs"
        >
          {list.kind === "loading" ? (
            <PagesSkeleton />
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
            <PagesTable owners={owners} pages={matching} />
          )}
        </div>
        {list.kind === "loaded" && list.listed.leavesOutOlderPages ? (
          <p className="text-muted-foreground mt-3 text-xs">
            Only the newest artifacts are listed. Older ones still open from
            their links.
          </p>
        ) : null}
      </section>
    </div>
  );
}

function PageFilters({
  disabled,
  filter,
  onChange,
  owners,
}: Readonly<{
  disabled: boolean;
  filter: PageFilter;
  onChange: (filter: PageFilter) => void;
  owners: readonly PageOwner[];
}>) {
  const ownerId = useId();
  return (
    <div className="mt-5 flex flex-wrap items-center gap-3">
      <Tabs
        onValueChange={(scope) =>
          onChange({ ...filter, scope: PageScopeSchema.parse(scope) })
        }
        value={filter.scope}
      >
        <TabsList aria-label="Which artifacts to show">
          <TabsTrigger disabled={disabled} value="all">
            All
          </TabsTrigger>
          <TabsTrigger disabled={disabled} value="mine">
            Mine
          </TabsTrigger>
          <TabsTrigger disabled={disabled} value="shared">
            Shared with me
          </TabsTrigger>
        </TabsList>
      </Tabs>
      <div className="relative min-w-48 flex-1">
        <Search
          aria-hidden
          className="text-muted-foreground pointer-events-none absolute start-3 top-1/2 size-4 -translate-y-1/2"
        />
        <Input
          aria-label="Search artifacts"
          className="bg-card ps-9"
          disabled={disabled}
          onChange={(event) =>
            onChange({ ...filter, search: event.target.value })
          }
          placeholder="Search artifacts"
          type="search"
          value={filter.search}
        />
      </div>
      <div className="flex items-center gap-2">
        <label className="text-muted-foreground text-sm" htmlFor={ownerId}>
          Person
        </label>
        <Select
          disabled={disabled}
          onValueChange={(owner) =>
            onChange({
              ...filter,
              ownerEmail: owner === ANYONE ? "" : owner,
            })
          }
          value={filter.ownerEmail || ANYONE}
        >
          <SelectTrigger className="bg-card w-40" id={ownerId}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ANYONE}>Anyone</SelectItem>
            {owners.map((owner) => (
              <SelectItem key={owner.email} value={owner.email}>
                {owner.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
    </div>
  );
}

function PagesTable({
  owners,
  pages,
}: Readonly<{ owners: readonly PageOwner[]; pages: readonly VisiblePage[] }>) {
  const colorIndexes = new Map(
    owners.map(({ email }, index) => [email, index]),
  );
  return (
    <Table className="table-fixed">
      <TableHeader>
        <TableRow>
          <TableHead>Artifact</TableHead>
          <TableHead className="hidden w-40 @2xl:table-cell">By</TableHead>
          <TableHead className="hidden w-48 @2xl:table-cell">
            Who can see
          </TableHead>
          <TableHead className="w-32">Updated</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {pages.map((page) => (
          <PageRow
            key={page.id}
            ownerColor={colorIndexes.get(page.owner.email) ?? 0}
            page={page}
          />
        ))}
      </TableBody>
    </Table>
  );
}

function PageRow({
  ownerColor,
  page,
}: Readonly<{ ownerColor: number; page: VisiblePage }>) {
  const intent = useDocumentIntent({ disabled: false, fileId: page.id });
  const access = describeAccess(page);
  return (
    <TableRow className="hover:bg-accent/60 focus-within:bg-accent/60 group/page relative">
      <TableCell>
        <div className="flex items-center gap-3">
          <PixelCritter
            className="motion-safe:transition-transform motion-safe:group-hover/page:-translate-y-0.5"
            colorIndex={ownerColor}
            shapeSeed={page.id}
          />
          <div className="min-w-0">
            <Link
              {...intent}
              className="focus-visible:after:ring-ring line-clamp-2 font-medium wrap-break-word outline-none after:absolute after:inset-0 focus-visible:after:ring-2 focus-visible:after:ring-inset"
              href={pageHref(page)}
              prefetch={false}
              title={page.title}
            >
              {page.title}
            </Link>
            <p className="text-muted-foreground mt-0.5 truncate text-xs @2xl:hidden">
              {page.owner.name} · {access.summary}
            </p>
          </div>
        </div>
      </TableCell>
      <TableCell
        className="text-muted-foreground hidden truncate @2xl:table-cell"
        title={page.owner.email}
      >
        {page.owner.name}
      </TableCell>
      <TableCell className="text-muted-foreground hidden truncate @2xl:table-cell">
        <span className="relative" title={access.detail}>
          {access.summary}
        </span>
      </TableCell>
      <TableCell className="text-muted-foreground truncate">
        {relativeTime(page.modifiedTime)}
      </TableCell>
    </TableRow>
  );
}

function PagesSkeleton() {
  return (
    <>
      <p className="sr-only" role="status">
        Loading artifacts…
      </p>
      <div aria-hidden="true">
        {SKELETON_ROWS.map((width) => (
          <div
            className="flex h-14 items-center gap-3 border-b px-4 last:border-b-0"
            key={width}
          >
            <span className="bg-muted size-8 shrink-0 rounded-sm" />
            <span className={cn("bg-muted h-4 rounded-sm", width)} />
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
    <div className="flex flex-col items-center px-5 py-12 text-center">
      <PixelCritter
        className="size-14"
        colorIndex={0}
        shapeSeed="nobody-home"
      />
      <p className="text-foreground mt-3 text-sm font-medium">{title}</p>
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
