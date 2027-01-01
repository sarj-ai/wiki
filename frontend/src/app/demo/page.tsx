import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";

import { DemoWorkspace } from "@/components/wiki-demo/demo-workspace";
import { DocumentLoading } from "@/components/wiki-document/document-loading";

const DEMO_TITLE = "Sarj Wiki · Public demo";
const DEMO_DESCRIPTION =
  "Compare original drafts with the Google Docs produced by Wiki Unslop and Format.";

export const metadata: Metadata = {
  alternates: { canonical: "https://wiki.sarj.ai/demo" },
  description: DEMO_DESCRIPTION,
  openGraph: {
    description: DEMO_DESCRIPTION,
    siteName: "Sarj Wiki",
    title: DEMO_TITLE,
    type: "website",
    url: "https://wiki.sarj.ai/demo",
  },
  title: { absolute: DEMO_TITLE },
  twitter: {
    card: "summary",
    description: DEMO_DESCRIPTION,
    title: DEMO_TITLE,
  },
};

export default async function DemoPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { file } = await searchParams;
  if (file === "latency-workbook") {
    redirect("/demo");
  }
  return (
    <Suspense fallback={<DocumentLoading label="Opening the demo…" />}>
      <DemoWorkspace />
    </Suspense>
  );
}
