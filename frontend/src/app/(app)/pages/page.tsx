import type { Metadata } from "next";

import { PagesLoader } from "@/components/pages/pages-loader";

export const metadata: Metadata = { title: "Pages" };

export default function PublishedPagesPage() {
  return <PagesLoader />;
}
