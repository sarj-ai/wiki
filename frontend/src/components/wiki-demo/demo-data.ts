import { MIME_DOC, MIME_SHEET } from "@/types/wiki";

export interface DemoFile {
  description: string;
  downloadFilename: string;
  downloadUrl: string;
  format: string;
  id: string;
  keywords: string;
  mimeType: string;
  name: string;
  previewUrl: string;
  viewUrl: string;
}

export const DEMO_WORKSPACE_NAME = "Sarj Wiki";
export const DEMO_SEARCH_SUGGESTION = "Try “roadmap”, “marketing”, or “API”.";

interface DemoRow {
  description: string;
  files: readonly [DemoFile, DemoFile?];
  name: string;
}

function examplePair(
  id: string,
  name: string,
  description: string,
  before: { documentId: string },
  after: { documentId: string },
): DemoRow {
  return {
    description,
    files: [
      documentFile(before.documentId, {
        description: "Raw AI output, pasted into a Google Doc.",
        downloadFilename: `${id}-before.docx`,
        id: `${id}-before`,
        keywords: `before raw markdown ${description}`,
        name: `${name} (before)`,
      }),
      documentFile(after.documentId, {
        description: "The same words after Sarj Wiki's Format.",
        downloadFilename: `${id}-after.docx`,
        id: `${id}-after`,
        keywords: `after format ${description}`,
        name: `${name} (after)`,
      }),
    ],
    name,
  };
}

function documentFile(
  documentId: string,
  details: Pick<
    DemoFile,
    "description" | "downloadFilename" | "id" | "keywords" | "name"
  >,
): DemoFile {
  const base = `https://docs.google.com/document/d/${documentId}`;
  const preview = `${base}/preview`;
  return {
    ...details,
    downloadUrl: `${base}/export?format=docx`,
    format: "Document",
    mimeType: MIME_DOC,
    previewUrl: preview,
    viewUrl: preview,
  };
}

const WORKBOOK_BASE =
  "https://docs.google.com/spreadsheets/d/1YdtEf6kXaO5t9-hg9BD4o7QExJsikqfmhoiTSDP0oP0";
const WORKBOOK_PREVIEW = `${WORKBOOK_BASE}/preview#gid=1206284419`;

const WORKBOOK_FILE: DemoFile = {
  description: "Google SRE latency and bandwidth reference numbers.",
  downloadFilename: "numbers-workbook.xlsx",
  downloadUrl: `${WORKBOOK_BASE}/export?format=xlsx`,
  format: "Spreadsheet",
  id: "latency-workbook",
  keywords:
    "numbers programmer latency workbook spreadsheet formulas units conversions comparison calculations Google SRE reference",
  mimeType: MIME_SHEET,
  name: "Numbers All Programmers Should Know",
  previewUrl: WORKBOOK_PREVIEW,
  viewUrl: WORKBOOK_PREVIEW,
};

export const DEMO_SIDEBAR_ROWS: readonly DemoRow[] = [
  examplePair(
    "product-roadmap",
    "Product roadmap",
    "Status, key results and risks",
    { documentId: "1IPUelkfApw14OeYZS-f0iVOI2zc9yMB7CHToIHGZnSk" },
    { documentId: "1VtO3HyEoJEi7w6T-vgdfCphcF7m68I3oHGHdw-C3yB8" },
  ),
  examplePair(
    "marketing-plan",
    "Marketing plan",
    "Targets, budget and campaigns",
    { documentId: "1LM-DuR-qgyRG2giGq_0b8B5ZoiEyJ7-FwrE8fQK_Z9U" },
    { documentId: "1M9QjS5lvd1kVy02MALgSdyUQhUhmzdb_0ogbFdW0xbs" },
  ),
  examplePair(
    "api-launch",
    "API launch guide",
    "Code, events and error fixes",
    { documentId: "1Td0Q34jIMlEBxZc9jmy-Z47DIsbwcqoFSyxpVdaTMeM" },
    { documentId: "17dJW5T2whk9p2aqhUiNl2j3PGG-aMizOPNmossqYvxc" },
  ),
  {
    description: "Latency and bandwidth reference sheet",
    files: [WORKBOOK_FILE],
    name: WORKBOOK_FILE.name,
  },
];

export const DEMO_FILES: readonly DemoFile[] = DEMO_SIDEBAR_ROWS.flatMap(
  ({ files }) => files.filter((file) => file !== undefined),
);

const DRAFT_BASE =
  "https://docs.google.com/document/d/1ld4ojYAI6fZwS0NTqkz6DVNx12Mdypsv8kWhA6zVco8";
export const PUBLIC_DEMO_FILES: readonly DemoFile[] = [
  ...DEMO_FILES,
  {
    description: "An AI draft refined into a concise Google SRE reference.",
    downloadFilename: "numbers-ai-draft.docx",
    downloadUrl: `${DRAFT_BASE}/export?format=docx&tab=t.0`,
    format: "Document",
    id: "ai-draft",
    keywords:
      "numbers programmer AI draft document prose Google SRE latency reference",
    mimeType: MIME_DOC,
    name: "AI draft",
    previewUrl: `${DRAFT_BASE}/preview`,
    viewUrl: `${DRAFT_BASE}/preview`,
  },
];

export const DEFAULT_DEMO_ID = "product-roadmap-after";

export function demoFileFor(id: null | string): DemoFile {
  return (
    PUBLIC_DEMO_FILES.find((file) => file.id === id) ??
    demoFileFor(DEFAULT_DEMO_ID)
  );
}

export function demoHref(file: DemoFile): `/demo?file=${string}` {
  return `/demo?file=${encodeURIComponent(file.id)}`;
}

export function demoVersionsOf(
  file: DemoFile,
): null | { after: DemoFile; before: DemoFile } {
  for (const { files } of DEMO_SIDEBAR_ROWS) {
    const [before, after] = files;
    if (after !== undefined && files.includes(file)) return { after, before };
  }
  return null;
}
