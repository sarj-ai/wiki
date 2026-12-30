"use client";

import { useRef, useState } from "react";

import { useSkill } from "@/hooks/use-skills";
import { cn } from "@/lib/utils";
import type { Skill } from "@/types/wiki";

const FRAME =
  "bg-card pointer-events-none fixed start-0 top-0 z-50 h-63 w-md overflow-hidden rounded-2xl border shadow-lg";
const WIDTH = 448;
const HEIGHT = 252;
const GAP = 24;

export function useSkillPreview() {
  const frame = useRef<HTMLDivElement>(null);
  const [pointed, setPointed] = useState<null | string>(null);

  const follow = (pointerX: number, pointerY: number) => {
    const right = pointerX + GAP;
    const fits = right + WIDTH + GAP <= window.innerWidth;
    const x = fits ? right : pointerX - GAP - WIDTH;
    const y = Math.min(
      Math.max(pointerY - HEIGHT / 2, GAP),
      window.innerHeight - HEIGHT - GAP,
    );
    frame.current?.style.setProperty("translate", `${x}px ${y}px`);
  };
  return {
    follow,
    frame,
    leave: () => setPointed(null),
    point: (skill: Skill) => setPointed(skill.hasCover ? skill.name : null),
    pointed,
  };
}

export function SkillPreview({
  frame,
  name,
}: Readonly<{
  frame: React.RefObject<HTMLDivElement | null>;
  name: null | string;
}>) {
  const cover = useSkill(name ?? "", name !== null).data?.cover;
  return (
    <div
      aria-hidden
      className={cn(
        FRAME,
        "opacity-0 transition-opacity duration-150 data-on:opacity-100 motion-reduce:transition-none",
      )}
      data-on={name !== null && cover ? "" : undefined}
      ref={frame}
    >
      {cover ? (
        <img
          alt=""
          className="size-full object-cover object-left-top"
          src={cover}
        />
      ) : null}
    </div>
  );
}
