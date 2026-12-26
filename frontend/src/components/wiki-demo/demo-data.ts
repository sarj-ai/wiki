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
export const DEMO_SEARCH_SUGGESTION = "Try “incident”, “unslop”, or “numbers”.";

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

const AI_BEFORE_FILE = documentFile(
  "1sOpAx9F5lZsZhzxK7ciM5CKog45UQ0M-Pne8zE0DGBo",
  {
    description:
      "The original checkout incident report, before Unslop and Format.",
    downloadFilename: "ai-example-before.docx",
    id: "unslop-ai-before",
    keywords:
      "unslop format before checkout incident review payment gateway timeline table rollback commands",
    name: "Incident Report (Before Unslop)",
  },
);

interface DemoRow {
  description: string;
  files: readonly [DemoFile, DemoFile?];
  name: string;
}

function examplePair(
  id: string,
  name: string,
  description: string,
  before: { documentId: string; words: string },
  after: { documentId: string; words: string },
): DemoRow {
  return {
    description,
    files: [
      documentFile(before.documentId, {
        description: `The AI draft, unchanged: ${before.words} words.`,
        downloadFilename: `${id}-before.docx`,
        id: `${id}-before`,
        keywords: `before draft ${description}`,
        name: `${name} (before)`,
      }),
      documentFile(after.documentId, {
        description: `After Unslop and Format: ${after.words} words.`,
        downloadFilename: `${id}-after.docx`,
        id: `${id}-after`,
        keywords: `after unslop format ${description}`,
        name: `${name} (after)`,
      }),
    ],
    name,
  };
}

const WORKBOOK_BASE =
  "https://docs.google.com/spreadsheets/d/1YdtEf6kXaO5t9-hg9BD4o7QExJsikqfmhoiTSDP0oP0";
const WORKBOOK_PREVIEW = `${WORKBOOK_BASE}/preview#gid=1206284419`;

const AI_AFTER_FILE = documentFile(
  "1NQ3WcuEHQ8IvzbK7A8ZSV5e5eKL4n25aW83oBEvUR1c",
  {
    description:
      "After Unslop and Format, with the timeline, commands and owners preserved.",
    downloadFilename: "ai-example-after.docx",
    id: "unslop-ai",
    keywords:
      "unslop format after checkout incident review payment gateway timeline table rollback commands",
    name: "Incident Report (after unslop)",
  },
);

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
  {
    description: "Why checkout failed, and the fixes",
    files: [AI_BEFORE_FILE, AI_AFTER_FILE],
    name: "Incident report",
  },
  examplePair(
    "app-update",
    "App update email",
    "What is new in a photo app",
    {
      documentId: "1kyNGSf8uHt4-G67Wu3ZJ_Fsu8CrlLlv2t0xKQ83IMtw",
      words: "411",
    },
    {
      documentId: "1bUJOHIvEceDk_Ev8_DWa3AjYS5nHkwN9UdDgZxV489Y",
      words: "223",
    },
  ),
  examplePair(
    "outage-message",
    "Outage message",
    "What failed, and what happens next",
    {
      documentId: "1dFTgEarIRMV8_W28R-ZlUla8L6qHqaOyDuxOZTtuelI",
      words: "389",
    },
    {
      documentId: "1fr8CPGBlraOP6b4Oh7kzle1p9F2bhR4oE-p2WgWoBEI",
      words: "247",
    },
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

export function demoFileFor(id: null | string): DemoFile {
  return PUBLIC_DEMO_FILES.find((file) => file.id === id) ?? AI_BEFORE_FILE;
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
