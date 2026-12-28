import { cn } from "@/lib/utils";

const SIDE = 8;
const CENTRE = (SIDE - 1) / 2;
const REACH = 5.1;

interface Pixel {
  className: string;
  column: number;
  row: number;
}

export function ArtifactGlyph({
  className,
  seed,
}: Readonly<{ className?: string; seed: string }>) {
  return (
    <svg
      aria-hidden="true"
      className={cn("size-10 shrink-0", className)}
      shapeRendering="crispEdges"
      viewBox={`0 0 ${SIDE} ${SIDE}`}
    >
      {glyphPixels(seed).map((pixel) => (
        <rect
          className={pixel.className}
          height="1"
          key={`${pixel.column}-${pixel.row}`}
          width="1"
          x={pixel.column}
          y={pixel.row}
        />
      ))}
    </svg>
  );
}

function glyphPixels(seed: string): Pixel[] {
  const nextRandom = randomFrom(hashText(seed));
  const pixels: Pixel[] = [];
  for (let row = 0; row < SIDE; row += 1)
    for (let column = 0; column < SIDE / 2; column += 1) {
      const chance = 1 - Math.hypot(row - CENTRE, column - CENTRE) / REACH;
      const isFilled = nextRandom() < chance;
      const className = toneClassName(nextRandom());
      if (isFilled)
        pixels.push(
          { className, column, row },
          { className, column: SIDE - 1 - column, row },
        );
    }
  return pixels;
}

function toneClassName(random: number): string {
  if (random < 0.6)
    return "fill-(--purple-100) group-hover/artifact:fill-white dark:fill-(--purple-20) dark:group-hover/artifact:fill-white";
  if (random < 0.85)
    return "fill-(--purple-60) group-hover/artifact:fill-(--purple-30)";
  return "fill-(--purple-30) group-hover/artifact:fill-(--purple-60) dark:fill-(--purple-80) dark:group-hover/artifact:fill-(--purple-60)";
}

function randomFrom(seed: number): () => number {
  let state = seed;
  return () => {
    state = Math.imul(state ^ (state >>> 15), 2_246_822_519) + 2_654_435_769;
    return (state >>> 0) / 4_294_967_296;
  };
}

function hashText(text: string): number {
  let hash = 2_166_136_261;
  for (const letter of text)
    hash = Math.imul(hash ^ (letter.codePointAt(0) ?? 0), 16_777_619);
  return hash >>> 0;
}
