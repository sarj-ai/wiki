"use client";

import { toast } from "sonner";

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  type Agent,
  AGENTS,
  installCommand,
  installScope,
} from "@/lib/skill-install";
import type { Skill, SkillCatalog } from "@/types/wiki";

export function InstallMenu({
  catalog,
  children,
  skill,
}: Readonly<{
  catalog: SkillCatalog;
  children: React.ReactNode;
  skill: Skill;
}>) {
  const copy = async (agent: Agent) => {
    try {
      await navigator.clipboard.writeText(
        installCommand(agent.id, catalog, skill),
      );
      toast.success(`${agent.label} command copied`, {
        description: `Paste it in Terminal. ${installScope(agent.id, skill)}`,
      });
    } catch {
      toast.error("The command could not be copied");
    }
  };
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>{children}</DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-52">
        <DropdownMenuLabel className="text-muted-foreground text-xs font-medium">
          Copy install command
        </DropdownMenuLabel>
        {AGENTS.map((agent) => (
          <DropdownMenuItem
            key={agent.id}
            onSelect={() => {
              void copy(agent).catch(() =>
                console.warn("Install command could not be copied"),
              );
            }}
          >
            {agent.label}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
