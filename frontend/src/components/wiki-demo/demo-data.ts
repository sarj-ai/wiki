import { MIME_DOC } from "@/types/wiki";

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

interface ExampleOrigin {
  readonly after: string;
  readonly before: string;
  readonly keywords: string;
}

const PASTED_DRAFT = {
  after: "The same words after Sarj Wiki's Format.",
  before: "Raw AI output, pasted into a Google Doc.",
  keywords: "raw markdown",
} as const satisfies ExampleOrigin;
const DRIVE_IMPORT = {
  after: "A copy of that document after Sarj Wiki's Format.",
  before: "Google Drive's own import of a Markdown file.",
  keywords: "google drive markdown import",
} as const satisfies ExampleOrigin;

function examplePair(
  id: string,
  name: string,
  description: string,
  origin: ExampleOrigin,
  before: { documentId: string },
  after: { documentId: string },
): DemoRow {
  return {
    description,
    files: [
      documentFile(before.documentId, {
        description: origin.before,
        downloadFilename: `${id}-before.docx`,
        id: `${id}-before`,
        keywords: `before ${origin.keywords} ${description}`,
        name: `${name} (before)`,
      }),
      documentFile(after.documentId, {
        description: origin.after,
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

export const DEMO_SIDEBAR_ROWS: readonly DemoRow[] = [
  examplePair(
    "product-roadmap",
    "Product roadmap",
    "Status, key results and risks",
    PASTED_DRAFT,
    { documentId: "1IPUelkfApw14OeYZS-f0iVOI2zc9yMB7CHToIHGZnSk" },
    { documentId: "1VtO3HyEoJEi7w6T-vgdfCphcF7m68I3oHGHdw-C3yB8" },
  ),
  examplePair(
    "launch-decision",
    "Launch decision",
    "Recommendation, readiness and tasks",
    DRIVE_IMPORT,
    { documentId: "1oKh6hs9KBBwl8bk6D6xhGE8UsnOT2kGjo3Wg3DETdfs" },
    { documentId: "12UYLm90FSNrCAsutZmSZJgFYA1exC-ta9GCMN2B_YEg" },
  ),
  examplePair(
    "marketing-plan",
    "Marketing plan",
    "Targets, budget and campaigns",
    PASTED_DRAFT,
    { documentId: "1LM-DuR-qgyRG2giGq_0b8B5ZoiEyJ7-FwrE8fQK_Z9U" },
    { documentId: "1M9QjS5lvd1kVy02MALgSdyUQhUhmzdb_0ogbFdW0xbs" },
  ),
  examplePair(
    "api-launch",
    "API launch guide",
    "Code, events and error fixes",
    PASTED_DRAFT,
    { documentId: "1Td0Q34jIMlEBxZc9jmy-Z47DIsbwcqoFSyxpVdaTMeM" },
    { documentId: "17dJW5T2whk9p2aqhUiNl2j3PGG-aMizOPNmossqYvxc" },
  ),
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
