import Link from "next/link";

import { Button } from "@/components/ui/button";

import { type DemoFile, demoHref, demoVersionsOf } from "./demo-data";

export function DemoCompare({ file }: { readonly file: DemoFile }) {
  const versions = demoVersionsOf(file);
  if (versions === null) return null;
  const { after, before } = versions;
  return (
    <div className="bg-background flex min-h-10 shrink-0 items-center gap-3 border-b px-4 py-1">
      <nav
        aria-label="Compare versions"
        className="bg-muted/40 inline-flex shrink-0 items-center gap-0.5 rounded-md border p-0.5"
      >
        <VersionLink current={file === before} file={before} label="Before" />
        <VersionLink current={file === after} file={after} label="After" />
      </nav>
      <p className="text-muted-foreground min-w-0 text-xs">
        {file.description}
      </p>
    </div>
  );
}

function VersionLink({
  current,
  file,
  label,
}: {
  readonly current: boolean;
  readonly file: DemoFile;
  readonly label: string;
}) {
  return (
    <Button asChild size="sm" variant={current ? "secondary" : "ghost"}>
      <Link
        aria-current={current ? "page" : undefined}
        href={demoHref(file)}
        prefetch={false}
      >
        {label}
      </Link>
    </Button>
  );
}
