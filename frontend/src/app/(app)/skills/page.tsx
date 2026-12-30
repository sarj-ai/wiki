import type { Metadata } from "next";
import { Suspense } from "react";

import { SkillsView } from "@/components/skills/skills-view";

export const metadata: Metadata = { title: "Skills" };

export default function SkillsPage() {
  return (
    <Suspense>
      <SkillsView />
    </Suspense>
  );
}
