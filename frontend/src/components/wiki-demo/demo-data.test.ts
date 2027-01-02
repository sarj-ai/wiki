import { describe, expect, it } from "vitest";

import { MIME_DOC } from "@/types/wiki";

import {
  DEMO_FILES,
  DEMO_SIDEBAR_ROWS,
  demoFileFor,
  demoHref,
  demoVersionsOf,
} from "./demo-data";

describe("public demo file selection", () => {
  it("opens the formatted roadmap and lists it first", () => {
    expect(demoFileFor(null).id).toBe("product-roadmap-after");
    expect(DEMO_SIDEBAR_ROWS.map(({ files }) => files[0].id)).toEqual([
      "product-roadmap-before",
      "launch-decision-before",
      "marketing-plan-before",
      "api-launch-before",
    ]);
    expect(demoFileFor("latency-workbook").id).toBe("product-roadmap-after");
  });

  it("uses every id and Google document once", () => {
    const ids = DEMO_FILES.map(({ id }) => id);
    const documents = DEMO_FILES.map(({ viewUrl }) => viewUrl);
    expect(new Set(ids).size).toBe(ids.length);
    expect(new Set(documents).size).toBe(documents.length);
  });

  it("says how each before document was made", () => {
    expect(demoFileFor("launch-decision-before").description).toBe(
      "Google Drive's own import of a Markdown file.",
    );
    expect(demoFileFor("product-roadmap-before").description).toBe(
      "Raw AI output, pasted into a Google Doc.",
    );
  });

  it("lists the draft before the finished document in every example", () => {
    const examples = DEMO_SIDEBAR_ROWS.filter(({ files }) => files.length > 1);
    expect(examples.length).toBeGreaterThan(1);
    for (const { files } of examples) {
      const [before, after] = files;
      expect(before.id).toMatch(/-before$/);
      expect(demoVersionsOf(before)).toEqual({ after, before });
      expect(before.mimeType).toBe(MIME_DOC);
    }
  });

  it.each(DEMO_FILES)("selects the configured $id row", (file) => {
    expect(demoFileFor(file.id)).toBe(file);
    expect(demoHref(file)).toBe(`/demo?file=${file.id}`);
  });

  it.each([
    "unknown",
    "unslop-ai-before",
    "unslop-ai",
    "app-update-after",
    "parent-letter-after",
    "wiki-overview",
    "wiki-statistics",
    "wiki-walkthrough",
    "1Ks_EO_8tzXNgUKLgrXgbcOSSGAXlNWKb8zeiDRqBGEo",
    "https://docs.google.com/document/d/private-id/edit",
    "https://evil.example/preview",
    "../api/wiki/files/private-id",
    "<script>alert(1)</script>",
  ])(
    "resolves an unknown selector to the formatted roadmap: %s",
    (selector) => {
      const selected = demoFileFor(selector);
      expect(selected).toBe(demoFileFor(null));
      expect(DEMO_FILES).toContain(selected);
      expect(demoHref(selected)).not.toContain(encodeURIComponent(selector));
    },
  );
});
