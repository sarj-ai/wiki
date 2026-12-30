"use client";

import { Link2, MoreHorizontal, Pencil, Trash2, Users } from "lucide-react";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { ArtifactAccessDialog } from "@/components/pages/artifact-access-dialog";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { FocusReturnProvider } from "@/components/ui/focus-return";
import { NamePromptDialog } from "@/components/wiki-sidebar/name-prompt-dialog";
import { useDeletePage, useRenamePage } from "@/hooks/use-page-mutations";
import { runWithErrorToast } from "@/lib/mutation-toast";
import { describeFailure } from "@/lib/page-sharing";
import { cn } from "@/lib/utils";
import type { PageAccess } from "@/types/wiki";

type OwnerDialog = "access" | "delete" | "rename";

export function ArtifactMenu({
  className,
  onDeleted,
  page,
}: Readonly<{
  className?: string;
  onDeleted?: () => void;
  page: { access: PageAccess | undefined; id: string; title: string };
}>) {
  const [dialog, setDialog] = useState<OwnerDialog>();
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const { access, id, title } = page;
  const copyLink = async () => {
    const link = new URL(`/d/${encodeURIComponent(id)}`, location.origin);
    await navigator.clipboard.writeText(link.href);
    toast.success("Link copied");
  };
  return (
    <FocusReturnProvider targetRef={triggerRef}>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            aria-label={`Actions for ${title}`}
            className={cn("shrink-0", className)}
            ref={triggerRef}
            size="icon-sm"
            variant="ghost"
          >
            <MoreHorizontal />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-44">
          <DropdownMenuItem
            onSelect={() => {
              copyLink().catch(() =>
                toast.error("The link could not be copied"),
              );
            }}
          >
            <Link2 />
            Copy link
          </DropdownMenuItem>
          {access ? (
            <>
              <DropdownMenuItem onSelect={() => setDialog("access")}>
                <Users />
                Change access
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => setDialog("rename")}>
                <Pencil />
                Rename
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                onSelect={() => setDialog("delete")}
                variant="destructive"
              >
                <Trash2 />
                Delete
              </DropdownMenuItem>
            </>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>
      {access ? (
        <OwnerDialogs
          dialog={dialog}
          onClose={() => setDialog(undefined)}
          onDeleted={onDeleted}
          page={{ id, title }}
        />
      ) : null}
    </FocusReturnProvider>
  );
}

function OwnerDialogs({
  dialog,
  onClose,
  onDeleted,
  page,
}: Readonly<{
  dialog: OwnerDialog | undefined;
  onClose: () => void;
  onDeleted: (() => void) | undefined;
  page: { id: string; title: string };
}>) {
  const renamePage = useRenamePage(page.id);
  const { deletePage, isDeleting } = useDeletePage(page.id);
  const closeUnlessOpen = (open: boolean) => {
    if (!open) onClose();
  };
  const rename = async (name: string) => {
    if (name === page.title) return;
    await runWithErrorToast(
      async () => {
        await renamePage(name);
        toast.success("Renamed");
      },
      (error) => describeFailure(error, "The artifact could not be renamed"),
    );
  };
  const remove = async () => {
    await deletePage();
    toast.success("Moved to the trash in Google Drive");
    onClose();
    onDeleted?.();
  };
  return (
    <>
      <ArtifactAccessDialog
        onOpenChange={closeUnlessOpen}
        open={dialog === "access"}
        page={page}
      />
      <NamePromptDialog
        confirmLabel="Rename"
        defaultValue={page.title}
        onConfirm={rename}
        onOpenChange={closeUnlessOpen}
        open={dialog === "rename"}
        title="Rename artifact"
      />
      <AlertDialog
        onOpenChange={(open) => {
          if (!isDeleting) closeUnlessOpen(open);
        }}
        open={dialog === "delete"}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete this artifact?</AlertDialogTitle>
            <AlertDialogDescription className="wrap-anywhere">
              The wiki link to &ldquo;{page.title}&rdquo; stops working, and the
              file stays in the Google Drive trash for 30 days. Until then you
              can restore it, and people you shared it with can still open it in
              Google Drive. To close it to them now, first remove everyone in
              Change access.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isDeleting}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              disabled={isDeleting}
              onClick={(event) => {
                event.preventDefault();
                remove().catch((error: unknown) => {
                  onClose();
                  toast.error(
                    describeFailure(error, "The artifact could not be deleted"),
                  );
                });
              }}
            >
              {isDeleting ? "Deleting…" : "Delete"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
