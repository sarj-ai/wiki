"use client";

import {
  hashKey,
  type QueryClient,
  useQueryClient,
} from "@tanstack/react-query";

import { setPageAudienceAction } from "@/app/actions/wiki-actions";
import { useSessionMutation } from "@/hooks/use-session-mutation";
import { useDeleteFile, useRenameFile } from "@/hooks/use-wiki-mutations";
import { ownPageQueryOptions } from "@/hooks/use-wiki-tree";
import { runAction } from "@/lib/action-client";
import type { PageAudience } from "@/lib/generated/types.gen";
import { AccessChangedError, AccessNotCheckedError } from "@/lib/page-audience";
import { refreshArtifacts, refreshInBackground } from "@/lib/wiki-cache";
import { wikiKeys } from "@/lib/wiki-keys";
import type { PageAccess } from "@/types/wiki";

export function useSetPageAudience(pageId: string) {
  const queryClient = useQueryClient();
  return useSessionMutation({
    mutationFn: async (
      { audience, replaces }: { audience: PageAudience; replaces: PageAccess },
      _context,
      session,
    ) => {
      await requireSameAccess(queryClient, pageId, replaces);
      session.throwIfAborted();
      return await runAction(
        async () => await setPageAudienceAction(pageId, audience),
        session,
      );
    },
    onSettled: () => refreshArtifacts(queryClient, pageId),
  });
}

async function requireSameAccess(
  queryClient: QueryClient,
  pageId: string,
  expected: PageAccess,
): Promise<void> {
  const accessNow = await readAccessNow(queryClient, pageId);
  if (hashKey([accessNow]) !== hashKey([expected]))
    throw new AccessChangedError(accessNow);
}

async function readAccessNow(
  queryClient: QueryClient,
  pageId: string,
): Promise<PageAccess> {
  try {
    const page = await queryClient.query({
      ...ownPageQueryOptions(pageId),
      staleTime: 0,
    });
    return page.access;
  } catch (error: unknown) {
    throw new AccessNotCheckedError(error);
  }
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
