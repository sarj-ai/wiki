import { cn } from "@/lib/utils";

type Choices<Item> = readonly [Item, ...Item[]];

const EARS: Choices<readonly string[]> = [
  ["01000", "01000"],
  ["00100", "01100"],
  ["11000", "11000"],
  ["00010", "00010"],
  ["00000", "00110"],
  ["10000", "01000"],
];
const TORSO = ["01111", "11111", "11111", "11111", "01111"] as const;
const FEET: Choices<readonly string[]> = [
  ["01010", "01010"],
  ["01000", "11000"],
  ["01111", "01010"],
  ["10101", "00000"],
];
const COLORS = [
  "#d9337f",
  "#2f62e0",
  "#0c8a6a",
  "#8a3fd1",
  "#d2560f",
  "#0b83a8",
  "#a8283a",
  "#5b6b12",
  "#6a4a2f",
  "#3b3f8f",
] as const;
const EYE_WHITE = "#fff";
const PUPIL = "#241a42";
const BLUSH = "#ffb3d4";
const SIZE = 10;

interface Pixel {
  column: number;
  fill: string;
  row: number;
}

export function PixelCritter({
  className,
  colorIndex,
  shapeSeed,
}: Readonly<{
  className?: string;
  colorIndex: number;
  shapeSeed: string;
}>) {
  return (
    <svg
      aria-hidden="true"
      className={cn("size-8 shrink-0", className)}
      shapeRendering="crispEdges"
      viewBox={`0 0 ${SIZE} ${SIZE}`}
    >
      {critterPixels(shapeSeed, pick(COLORS, colorIndex)).map(
        ({ column, fill, row }) => (
          <rect
            fill={fill}
            height="1"
            key={`${column}-${row}`}
            width="1"
            x={column}
            y={row}
          />
        ),
      )}
    </svg>
  );
}

function critterPixels(seed: string, color: string): Pixel[] {
  const hash = hashText(seed);
  const fills = new Map<string, Pixel>();
  const paint = (column: number, row: number, fill: string) => {
    for (const mirrored of [column, SIZE - 1 - column])
      fills.set(`${mirrored}-${row}`, { column: mirrored, fill, row });
  };
  const body = [...pick(EARS, hash), ...TORSO, ...pick(FEET, hash >>> 5)];
  for (const [row, cells] of body.entries())
    for (let column = 0; column < cells.length; column += 1)
      if (cells[column] === "1") paint(column, row, color);
  paintEyes((hash >>> 9) % 3, paint);
  if ((hash >>> 12) % 3 > 0) paint(4, 5, EYE_WHITE);
  if ((hash >>> 15) % 2 > 0) paint(1, 5, BLUSH);
  return fills.values().toArray();
}

function paintEyes(
  style: number,
  paint: (column: number, row: number, fill: string) => void,
): void {
  paint(2, 3, EYE_WHITE);
  paint(2, 4, EYE_WHITE);
  if (style === 2) return;
  paint(3, 3, EYE_WHITE);
  paint(3, 4, EYE_WHITE);
  paint(style === 0 ? 3 : 2, 4, PUPIL);
}

function pick<Item>(items: Choices<Item>, hash: number): Item {
  return items[hash % items.length] ?? items[0];
}

function hashText(text: string): number {
  let hash = 2_166_136_261;
  for (const letter of text)
    hash = Math.imul(hash ^ (letter.codePointAt(0) ?? 0), 16_777_619);
  hash = Math.imul(hash ^ (hash >>> 15), 2_246_822_507);
  return (hash ^ (hash >>> 13)) >>> 0;
}
