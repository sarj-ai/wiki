import { readFileSync } from "node:fs";
import path from "node:path";
import { runInThisContext } from "node:vm";

import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

const ADDED_HTML = path.resolve(
  import.meta.dirname,
  "../../../backend/app/files/open_outside_links.html",
);
const XLINK = "http://www.w3.org/1999/xlink";

function runAddedScript(): void {
  const html = readFileSync(ADDED_HTML, "utf8").trim();
  runInThisContext(html.slice("<script>".length, -"</script>".length));
}

function linkTo(address: string, tag: "a" | "area" = "a"): HTMLElement {
  const link = document.createElement(tag);
  link.setAttribute("href", address);
  return link;
}

function click(target: Element): void {
  target.addEventListener("click", (event) => event.preventDefault());
  target.dispatchEvent(
    new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      composed: true,
    }),
  );
}

describe("the script the wiki adds to HTML artifacts", () => {
  beforeAll(() => {
    runAddedScript();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    document.body.replaceChildren();
  });

  it.each([
    ["a plain link", linkTo("https://example.test")],
    ["an upper-case address", linkTo("HTTP://example.test")],
    ["a link without a scheme", linkTo("//example.test")],
    ["an address that starts on a new line", linkTo("\n https://example.test")],
    ["an address with backslashes", linkTo(String.raw`\\example.test`)],
    ["another page of the wiki", linkTo(`${location.origin}/d/another`)],
    ["an image map", linkTo("https://example.test", "area")],
  ])("opens %s in a new tab", (_name, link) => {
    link.setAttribute("target", "_top");
    document.body.append(link);

    click(link);

    expect(link.getAttribute("target")).toBe("_blank");
  });

  it("opens links drawn by diagram tools in a new tab", () => {
    const link = document.createElementNS("http://www.w3.org/2000/svg", "a");
    link.setAttributeNS(XLINK, "xlink:href", "https://example.test");
    document.body.append(link);

    click(link);

    expect(link.getAttribute("target")).toBe("_blank");
  });

  it("finds the link around the clicked element, also in web components", () => {
    const host = document.createElement("div");
    const link = linkTo("https://example.test");
    const label = document.createElement("b");
    link.append(label);
    host.attachShadow({ mode: "open" }).append(link);
    document.body.append(host);

    click(label);

    expect(link.getAttribute("target")).toBe("_blank");
  });

  it("listens again when the artifact rewrites itself, which drops listeners", async () => {
    const listen = vi.spyOn(window, "addEventListener");
    const replaced = new Promise<void>((resolve) => {
      const observer = new MutationObserver(() => resolve());
      observer.observe(document, { childList: true });
    });
    const page = document.documentElement;

    page.remove();
    document.append(page);

    await replaced;
    expect(listen).toHaveBeenCalledWith("click", expect.any(Function), true);
  });

  it("removes its own element so the artifact's styles see only the artifact", () => {
    const added = document.createElement("script");
    document.body.append(added);
    vi.spyOn(document, "currentScript", "get").mockReturnValue(added);

    runAddedScript();

    expect(added.isConnected).toBe(false);
  });

  it.each([
    ["a section of the artifact", linkTo("#totals")],
    ["a section addressed in full", linkTo(`${location.href}#totals`)],
    ["a link the artifact's own router handles", linkTo("/pricing?view=1")],
    ["an e-mail address", linkTo("mailto:sara@example.test")],
    ["an anchor without an address", document.createElement("a")],
  ])("leaves %s alone", (_name, link) => {
    document.body.append(link);

    click(link);

    expect(link.getAttribute("target")).toBeNull();
  });
});
