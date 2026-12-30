"use client";

import { queryOptions, useQuery } from "@tanstack/react-query";

import { proposeSkillAction } from "@/app/actions/wiki-actions";
import { useSessionMutation } from "@/hooks/use-session-mutation";
import { runAction } from "@/lib/action-client";
import type { SkillProposal } from "@/lib/generated/types.gen";
import { wikiKeys } from "@/lib/wiki-keys";
import { WIKI_READ_API } from "@/lib/wiki-read-api";

const SKILLS_STALE_MS = 60_000;

export function useSkills() {
  return useQuery(skillsQueryOptions());
}

export function useSkill(name: string, enabled = true) {
  return useQuery({ ...skillQueryOptions(name), enabled });
}

export function useProposeSkill() {
  return useSessionMutation({
    mutationFn: async (proposal: SkillProposal, _context, session) =>
      await runAction(async () => await proposeSkillAction(proposal), session),
  });
}

function skillsQueryOptions() {
  return queryOptions({
    queryFn: async ({ signal }) => await WIKI_READ_API.listSkills(signal),
    queryKey: wikiKeys.skills,
    staleTime: SKILLS_STALE_MS,
  });
}

function skillQueryOptions(name: string) {
  return queryOptions({
    queryFn: async ({ signal }) => await WIKI_READ_API.getSkill(name, signal),
    queryKey: wikiKeys.skill(name),
    staleTime: SKILLS_STALE_MS,
  });
}
