import type { Metadata } from "next";

import { PagesLoader } from "@/components/pages/pages-loader";

export const metadata: Metadata = { title: "Artifacts" };

export default function ArtifactsPage() {
  return <PagesLoader />;
}
