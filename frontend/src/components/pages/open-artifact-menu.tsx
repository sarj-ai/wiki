"use client";

import { useRouter } from "next/navigation";

import { ArtifactMenu } from "@/components/pages/artifact-menu";
import { useOwnPage } from "@/hooks/use-wiki-tree";

export function OpenArtifactMenu({ fileId }: Readonly<{ fileId: string }>) {
  const router = useRouter();
  const { data: page } = useOwnPage(fileId);
  return page ? (
    <ArtifactMenu onDeleted={() => router.push("/artifacts")} page={page} />
  ) : null;
}
