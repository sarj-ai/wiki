"use client";

import { PagesView } from "@/components/pages/pages-view";
import { useVisiblePages } from "@/hooks/use-wiki-tree";

export function PagesLoader() {
  const query = useVisiblePages();
  if (query.data)
    return <PagesView list={{ kind: "loaded", listed: query.data }} />;
  if (query.isError && !query.isFetching)
    return (
      <PagesView
        list={{
          kind: "failed",
          onRetry: () => {
            void query
              .refetch()
              .catch(() =>
                console.warn("Artifact list retry could not finish"),
              );
          },
        }}
      />
    );
  return <PagesView list={{ kind: "loading" }} />;
}
