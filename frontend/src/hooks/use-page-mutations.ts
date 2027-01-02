"use client";

import { useQueryClient } from "@tanstack/react-query";

import { changePageSharingAction } from "@/app/actions/wiki-actions";
import { useDriveWriteAuthorization } from "@/components/drive-write-authorization";
import { useSessionMutation } from "@/hooks/use-session-mutation";
import { useDeleteFile, useRenameFile } from "@/hooks/use-wiki-mutations";
import { runAction } from "@/lib/action-client";
import type { SharingChanges } from "@/lib/generated/types.gen";
import { refreshArtifacts, refreshInBackground } from "@/lib/wiki-cache";
import { wikiKeys } from "@/lib/wiki-keys";

export function useChangePageSharing(pageId: string) {
  const authorize = useDriveWriteAuthorization();
  const queryClient = useQueryClient();
  return useSessionMutation({
    mutationFn: async (changes: SharingChanges, _context, session) => {
      await authorize?.([{ fileId: pageId }], session);
      return await runAction(
        async () => await changePageSharingAction(pageId, changes),
        session,
      );
    },
    onSettled: () => refreshArtifacts(queryClient, pageId),
  });
}

export function useRenamePage(pageId: string) {
  const queryClient = useQueryClient();
  const renameFile = useRenameFile();
  return async (name: string) => {
    try {
      await renameFile.mutateAsync({ fileId: pageId, name });
    } catch (error: unknown) {
      refreshArtifacts(queryClient, pageId);
      throw error;
    }
  };
}

export function useDeletePage(pageId: string) {
  const queryClient = useQueryClient();
  const deleteFile = useDeleteFile();
  return {
    deletePage: async () => {
      try {
        await deleteFile.mutateAsync({
          driveId: undefined,
          fileId: pageId,
          parentFolderId: undefined,
        });
      } catch (error: unknown) {
        refreshArtifacts(queryClient, pageId);
        throw error;
      } finally {
        refreshInBackground(queryClient, [
          wikiKeys.driveTreePrefix,
          wikiKeys.folderFilesPrefix,
        ]);
      }
    },
    isDeleting: deleteFile.isPending,
  };
}
