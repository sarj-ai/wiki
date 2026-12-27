const RELATIVE_TIME_FORMAT = new Intl.RelativeTimeFormat("en", {
  numeric: "always",
});

const RELATIVE_TIME_UNITS: readonly (readonly [
  Intl.RelativeTimeFormatUnit,
  number,
])[] = [
  ["year", 31_536_000],
  ["month", 2_592_000],
  ["week", 604_800],
  ["day", 86_400],
  ["hour", 3600],
  ["minute", 60],
  ["second", 1],
];

export function relativeTime(iso: null | string): string {
  if (!iso) return "";
  const then = new Date(iso);
  if (Number.isNaN(then.getTime())) return "";
  const deltaSeconds = (then.getTime() - Date.now()) / 1000;
  const abs = Math.abs(deltaSeconds);
  for (const [unit, secondsPerUnit] of RELATIVE_TIME_UNITS) {
    if (abs >= secondsPerUnit || unit === "second") {
      return RELATIVE_TIME_FORMAT.format(
        Math.round(deltaSeconds / secondsPerUnit),
        unit,
      );
    }
  }
  return "";
}
