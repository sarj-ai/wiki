"use client";

import { LockKeyhole } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { SidebarProvider, useSidebar } from "@/components/ui/sidebar";
import { WorkspaceFrame } from "@/components/workspace-frame";
import type { DocumentMode } from "@/lib/file-urls";

import { DemoCompare } from "./demo-compare";
import { type DemoFile, demoFileFor, demoHref } from "./demo-data";
import { DemoPreview } from "./demo-preview";
import { DemoSearch } from "./demo-search";
import { DemoSidebar } from "./demo-sidebar";
import { DemoToolbar } from "./demo-toolbar";

export function DemoWorkspace() {
  return (
    <SidebarProvider persistState={false}>
      <DemoWorkspaceContent />
    </SidebarProvider>
  );
}

function DemoWorkspaceContent() {
  const params = useSearchParams();
  const file = demoFileFor(params.get("file"));
  const router = useRouter();
  const { setOpenMobile } = useSidebar();
  const [searchOpen, setSearchOpen] = useState(false);

  useEffect(() => {
    document.title = `${file.name} · Wiki demo`;
  }, [file.name]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat) return;
      if (
        (event.metaKey || event.ctrlKey) &&
        !event.altKey &&
        !event.shiftKey &&
        event.key.toLowerCase() === "k"
      ) {
        event.preventDefault();
        setSearchOpen((open) => !open);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const closeMobile = () => setOpenMobile(false);
  const selectFile = (selected: DemoFile) => {
    setSearchOpen(false);
    closeMobile();
    router.push(demoHref(selected));
  };

  return (
    <>
      <a
        className="bg-background focus-visible:ring-ring fixed top-2 left-2 z-50 -translate-y-20 rounded-md border px-3 py-2 text-sm focus:translate-y-0 focus-visible:ring-2"
        href="#demo-document"
      >
        Skip to document
      </a>
      <DemoSidebar
        file={file}
        onNavigate={closeMobile}
        onSearch={() => setSearchOpen(true)}
      />
      <WorkspaceFrame>
        <div className="flex h-full flex-col">
          <DemoCompare file={file} />
          <DemoDocument file={file} key={file.id} />
        </div>
      </WorkspaceFrame>
      <DemoSearch
        onOpenChange={setSearchOpen}
        onSelect={selectFile}
        open={searchOpen}
      />
    </>
  );
}

function DemoDocument({ file }: { file: DemoFile }) {
  const [documentMode, setDocumentMode] = useState<DocumentMode>("preview");
  const [reloadKey, setReloadKey] = useState(0);
  const reloadButton = useRef<HTMLButtonElement | null>(null);
  const reload = () => {
    reloadButton.current?.focus();
    setReloadKey((current) => current + 1);
  };
  return (
    <div
      className="focus-visible:outline-ring flex min-h-0 w-full flex-1 flex-col focus-visible:outline-2 focus-visible:-outline-offset-2"
      id="demo-document"
      tabIndex={-1}
    >
      <DemoToolbar
        documentMode={documentMode}
        file={file}
        onDocumentModeChange={setDocumentMode}
        onReload={reload}
        reloadButtonRef={reloadButton}
      />
      <DemoPreview
        documentMode={documentMode}
        file={file}
        key={reloadKey}
        onReload={reload}
      />
      <div className="bg-background text-muted-foreground flex h-7 shrink-0 items-center gap-1.5 border-t px-3 text-xs">
        <LockKeyhole aria-hidden className="size-3" />
        <span>Public demo · Read only</span>
      </div>
    </div>
  );
}
