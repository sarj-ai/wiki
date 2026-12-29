import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PagesLoader } from "@/components/pages/pages-loader";

const fetchMock = vi.fn<typeof fetch>();

function page(id: string) {
  return {
    access: null,
    "is_mine": false,
    "modified_time": null,
    owner: { email: "sara@example.test", name: null },
    "page_id": id,
    title: `Title ${id}`,
  };
}

function listed(pages: readonly unknown[], leavesOutOlderPages = false) {
  return Response.json({
    "leaves_out_older_pages": leavesOutOlderPages,
    pages,
  });
}

describe("PagesLoader", () => {
  let root: Root;
  let host: HTMLDivElement;
  let client: QueryClient;

  beforeEach(() => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
    client = new QueryClient({
      defaultOptions: { queries: { refetchOnMount: false, retry: false } },
    });
  });

  afterEach(() => {
    act(() => root.unmount());
    host.remove();
    client.clear();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  async function mount() {
    act(() =>
      root.render(
        <QueryClientProvider client={client}>
          <PagesLoader />
        </QueryClientProvider>,
      ),
    );
    await act(async () => {
      await vi.waitFor(() => {
        expect(host.querySelector("[aria-busy=true]")).toBeNull();
      });
    });
  }

  function press(name: string) {
    const button = [...host.querySelectorAll("button")].find(
      (candidate) => candidate.textContent.trim() === name,
    );
    act(() => button?.click());
  }

  it("opens each artifact in a new tab and picks a surprise only from what is shown", async () => {
    fetchMock.mockResolvedValue(listed([page("a"), page("b/c")]));
    await mount();

    const links = [...host.querySelectorAll("li a")];
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/d/a",
      "/d/b%2Fc",
    ]);
    expect(links.map((link) => link.getAttribute("target"))).toEqual([
      "_blank",
      "_blank",
    ]);
    const openTab = vi.spyOn(window, "open").mockReturnValue(null);
    press("Surprise me");
    expect(openTab).toHaveBeenCalledOnce();
    expect(["/d/a", "/d/b%2Fc"]).toContain(openTab.mock.calls[0]?.[0]);
  });

  it("recovers when the first load fails", async () => {
    fetchMock.mockRejectedValueOnce(new Error("offline"));
    fetchMock.mockResolvedValue(listed([page("a")], true));
    await mount();
    expect(host.textContent).toContain("could not be loaded");

    press("Try again");
    await act(async () => {
      await vi.waitFor(() => {
        expect(host.textContent).toContain("Title a");
      });
    });
    expect(host.textContent).toContain("Only the newest artifacts are listed");
  });

  it("explains an empty list", async () => {
    fetchMock.mockResolvedValue(listed([]));
    await mount();

    expect(host.textContent).toContain("No artifacts yet");
  });

  it("shows newly published artifacts when a reader comes back later", async () => {
    fetchMock.mockResolvedValueOnce(listed([page("a")]));
    fetchMock.mockResolvedValue(listed([page("a"), page("new")]));
    await mount();
    act(() => root.render(null));

    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 3_600_000);
    await mount();
    await act(async () => {
      await vi.waitFor(() => {
        expect(host.textContent).toContain("Title new");
      });
    });
  });
});
