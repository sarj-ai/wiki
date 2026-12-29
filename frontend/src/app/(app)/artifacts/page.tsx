import { GeistPixelSquare } from "geist/font/pixel/square";
import type { Metadata } from "next";

import { PagesLoader } from "@/components/pages/pages-loader";
import { cn } from "@/lib/utils";

export const metadata: Metadata = { title: "Artifacts" };

export default function ArtifactsPage() {
  return (
    <div className={cn(GeistPixelSquare.variable, "h-full")}>
      <PagesLoader />
    </div>
  );
}
