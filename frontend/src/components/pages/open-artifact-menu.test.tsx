import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { WikiToolbar } from "@/components/wiki-document/wiki-toolbar";
import { MIME_HTML, MIME_PDF } from "@/types/wiki";

const push = vi.hoisted(() => vi.fn<(href: string) => void>());

vi.mock("next/headers", () => ({
  cookies: vi.fn().mockResolvedValue({ get: () => ({ value: "token" }) }),
  headers: vi.fn().mockResolvedValue(new Headers()),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const PLAN = {
  access: {
    "can_be_changed": true,
    groups: [],
    "has_other_access": false,
    organization: null,
    people: [],
  },
  "modified_time": null,
  "page_id": "plan",
  title: "Plan",
};

const readOwnPage = vi.fn<() => Response>();

async function answer(input: Request | string, init?: RequestInit) {
  const { method, url } =
    input instanceof Request ? input : { method: init?.method, url: input };
  if (method === "DELETE") return new Response(null, { status: 204 });
  return await Promise.resolve(
    url.endsWith("/pages/plan")
      ? readOwnPage()
      : Response.json({}, { status: 404 }),
  );
}

function openFile(mimeType: string) {
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <WikiToolbar
        breadcrumb={[]}
        canEdit={false}
        documentMode="preview"
        driveId="drive"
        fileId="plan"
        mimeType={mimeType}
        onDocumentModeChange={vi.fn()}
        onReload={vi.fn()}
        parentFolderId="folder"
        title="Plan"
      />
    </QueryClientProvider>,
  );
}

describe("menu on an open artifact", () => {
  beforeEach(() => {
    readOwnPage.mockReset();
    vi.stubGlobal("fetch", answer);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("returns its publisher to the list after a delete", async () => {
    readOwnPage.mockReturnValue(Response.json(PLAN));
    openFile(MIME_HTML);
    const trigger = await screen.findByRole("button", {
      name: "Actions for Plan",
    });
    fireEvent.keyDown(trigger, { key: "Enter" });
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/artifacts"));
  });

  it("is absent for a reader", async () => {
    readOwnPage.mockReturnValue(Response.json({}, { status: 404 }));
    openFile(MIME_HTML);

    await waitFor(() => expect(readOwnPage).toHaveBeenCalledOnce());
    expect(screen.queryByRole("button", { name: /Actions for/u })).toBeNull();
  });

  it("is never looked up for a file that cannot be an artifact", () => {
    openFile(MIME_PDF);

    expect(readOwnPage).not.toHaveBeenCalled();
  });
});
