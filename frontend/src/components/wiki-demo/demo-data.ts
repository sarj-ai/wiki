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
    "parent-letter",
    "Letter to parents",
    "A school eye check and what to do",
    {
      documentId: "1GSxNwqkHsC5AQdAbQaQpyDdMnwkAHCK2U2XDar_eGU0",
      words: "489",
    },
    {
      documentId: "1lkMWJpzXLNe-nT-3IwJYTia7UCRiVeYiu2TOl4TldNo",
      words: "304",
    },
  ),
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
  examplePair(
    "membership-fees",
    "Membership fee letter",
    "New rowing club fees and options",
    {
      documentId: "1MjMhgpg49ehKzoX_e9gV2mzjuxI6PPtpcgHJgQWxL68",
      words: "370",
    },
    {
      documentId: "1QdgyzhCm4wRk9d-hP_qmJCWA1xY6O9v_46Uj7Su1bGk",
      words: "268",
    },
  ),
  examplePair(
    "library-renovation",
    "Library renovation",
    "Closing dates and borrowing rules",
    {
      documentId: "1NRAo1NK_BxD5--q6WOzessvID8Yha42CpqlsVkoYlG8",
      words: "431",
    },
    {
      documentId: "15Lah4rk2b2DfyU94hMw0FRUYOpbNesjn_nYoxEYi6Rs",
      words: "329",
    },
  ),
  examplePair(
    "delivery-rules",
    "New delivery rules",
    "Order times, minimums and charges",
    {
      documentId: "1jTaPcWGt0c9Dyl2_IHxQpx1SAHNnblIfl4fEPvNks3A",
      words: "417",
    },
    {
      documentId: "16YFwd1ezG1t6Ds2_tOZEgWK0gkP9qt9mgTeV5JN1XZE",
      words: "314",
    },
  ),
  examplePair(
    "volunteer-guide",
    "Volunteer guide",
    "First shift at an animal shelter",
    {
      documentId: "101NrSrRwjzhopouIE4QyRxs0F8_vNy5E_xB7Yv7aFAM",
      words: "494",
    },
    {
      documentId: "1QSNzRkZMOD5dPNtfQECKv-YBKWy_DkducAducg5p4uM",
      words: "381",
    },
  ),
  examplePair(
    "tenant-letter",
    "Letter to tenants",
    "New water pipes in an apartment block",
    {
      documentId: "1HCosX3axP5eWKiL3edZfpyuCjoHsOmcPPygqSzjbCck",
      words: "396",
    },
    {
      documentId: "1tmnD9qzyINJc3CetA7OEWUP08MltI94FGQBwabF921g",
      words: "311",
    },
  ),
  examplePair(
    "customer-faq",
    "Customer FAQ",
    "Prices and rules of a bike rental",
    {
      documentId: "1cpaKuiqTE6S1YdCPERk4CvjeEUt3uTa-DIP5vNrfBnM",
      words: "1,280",
    },
    {
      documentId: "1qHro5GDiaBm1mWbOf1SmB0pt1cye__EdAB3SAXZmsXs",
      words: "1,029",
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
