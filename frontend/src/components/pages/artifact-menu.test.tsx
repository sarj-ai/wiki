import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { toast } from "sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ArtifactMenu } from "@/components/pages/artifact-menu";
import { authKeys, wikiKeys } from "@/lib/wiki-keys";
import type { OwnPage, VisiblePages } from "@/types/wiki";

vi.mock("next/headers", () => ({
  cookies: vi.fn().mockResolvedValue({ get: () => ({ value: "token" }) }),
  headers: vi.fn().mockResolvedValue(new Headers()),
}));

const backend = vi.fn<(request: Request) => Promise<Response>>();
const PAGE: OwnPage = {
  access: {
    allowsComments: true,
    canBeChanged: true,
    groups: [],
    hasRolesSetInDrive: false,
    hasOtherAccess: false,
    organization: false,
    people: [],
  },
  id: "plan",
  title: "Plan",
};
const SAVED = {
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

function choose(name: string) {
  fireEvent.click(screen.getByRole("menuitem", { name }));
}

function press(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}

function answerSavesWith(...saves: Promise<Response>[]) {
  backend.mockImplementation(async (request) =>
    request.method === "PUT"
      ? ((await saves.shift()) ?? Response.json(SAVED))
      : Response.json(SAVED),
  );
}

function answerWith(accessNow: object) {
  backend.mockImplementation(async (request) =>
    request.method === "PUT"
      ? await Promise.resolve(Response.json(SAVED))
      : Response.json(accessNow),
  );
}

function sentAudience() {
  return backend.mock.calls
    .map(([request]) => request)
    .findLast(({ method }) => method === "PUT");
}

function openTo(...people: string[]) {
  return {
    ...SAVED,
    access: {
      ...SAVED.access,
      people: people.map((email) => ({ email, role: "comment" })),
    },
  };
}

describe("ArtifactMenu", () => {
  let client: QueryClient;

  beforeEach(() => {
    backend.mockReset();
    vi.stubGlobal(
      "fetch",
      async (input: Request | string, init?: RequestInit) =>
        backend(
          new Request(
            new URL(
              input instanceof Request ? input.url : input,
              "http://localhost:3000",
            ),
            input instanceof Request ? input : init,
          ),
        ),
    );
    client = new QueryClient();
    client.setQueryData(authKeys.me, {
      email: "owner@example.test",
      id: "owner",
    });
  });

  afterEach(() => {
    cleanup();
    client.clear();
    vi.unstubAllGlobals();
  });

  function openMenu(
    page: React.ComponentProps<typeof ArtifactMenu>["page"] = PAGE,
    onDeleted: () => void = vi.fn(),
  ) {
    render(
      <QueryClientProvider client={client}>
        <ArtifactMenu onDeleted={onDeleted} page={page} />
      </QueryClientProvider>,
    );
    fireEvent.keyDown(screen.getByRole("button", { name: /Actions for/u }), {
      key: "Enter",
    });
  }

  it("offers only the link to someone who did not publish the artifact", async () => {
    const copy = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    openMenu({ ...PAGE, access: undefined });

    expect(screen.getAllByRole("menuitem")).toHaveLength(1);
    choose("Copy link");
    await waitFor(() =>
      expect(copy).toHaveBeenCalledWith("http://localhost:3000/d/plan"),
    );
  });

  it("keeps the dialog open and explains when Google refuses an address", async () => {
    answerSavesWith(Promise.resolve(Response.json({}, { status: 400 })));
    openMenu();
    choose("Change access");
    fireEvent.click(
      await screen.findByRole("radio", { name: "People and groups I choose" }),
    );
    press("Save");
    expect(screen.getByRole("alert")).toHaveTextContent("Add at least one");
    expect(sentAudience()).toBeUndefined();

    fireEvent.change(screen.getByRole("textbox", { name: "People" }), {
      target: { value: "sara" },
    });
    press("Save");
    await expect(screen.findByText(/Google refused/u)).resolves.toBeVisible();
    press("Save");

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(sentAudience()?.url).toMatch(/\/pages\/plan\/audience$/u);
    await expect(sentAudience()?.json()).resolves.toEqual({
      "allow_comments": true,
      groups: [],
      kind: "named",
      people: ["sara@example.test"],
    });
  });

  it("starts from who can open it now, not from what the list last saw", async () => {
    answerSavesWith();
    client.setQueryData<OwnPage>(wikiKeys.page("plan"), {
      ...PAGE,
      access: { ...PAGE.access, people: ["removed@example.test"] },
    });
    openMenu({
      ...PAGE,
      access: { ...PAGE.access, people: ["removed@example.test"] },
    });
    choose("Change access");

    await expect(
      screen.findByRole("radio", { name: "Only me" }),
    ).resolves.toBeChecked();
    press("Save");
    await waitFor(() => expect(sentAudience()).toBeDefined());
    await expect(sentAudience()?.json()).resolves.toEqual({ kind: "only_me" });
  });

  it("stays open while saving, so a failure is never missed", async () => {
    const save = Promise.withResolvers<Response>();
    answerSavesWith(save.promise);
    openMenu();
    choose("Change access");
    await screen.findByRole("radio", { name: "Only me" });
    press("Save");
    await expect(screen.findByText("Saving…")).resolves.toBeVisible();

    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    save.resolve(Response.json({}, { status: 502 }));

    await expect(screen.findByRole("alert")).resolves.toHaveTextContent(
      "may be partly updated",
    );
  });

  it("saves nothing over a change it has not shown", async () => {
    backend.mockResolvedValueOnce(
      Response.json(openTo("sara@example.test", "omar@example.test")),
    );
    openMenu();
    choose("Change access");
    const people = await screen.findByRole("textbox", { name: "People" });
    fireEvent.change(people, { target: { value: "sara, omar, huda" } });

    answerWith(openTo("omar@example.test"));
    press("Save");

    await expect(screen.findByRole("alert")).resolves.toHaveTextContent(
      "nothing was saved this time. Now it is: omar@example.test, who can comment.",
    );
    expect(people).toHaveValue("sara, omar, huda");
    expect(sentAudience()).toBeUndefined();

    press("Save");
    await waitFor(() => expect(sentAudience()).toBeDefined());
    await expect(sentAudience()?.json()).resolves.toMatchObject({
      people: ["sara@example.test", "omar@example.test", "huda@example.test"],
    });
  });

  it("saves nothing when it cannot check who has access", async () => {
    backend.mockResolvedValueOnce(Response.json(openTo("omar@example.test")));
    openMenu();
    choose("Change access");
    const people = await screen.findByRole("textbox", { name: "People" });
    fireEvent.change(people, { target: { value: "sara" } });

    backend.mockRejectedValue(new TypeError("offline"));
    press("Save");

    await expect(screen.findByRole("alert")).resolves.toHaveTextContent(
      "could not check who can open it now, so nothing was saved",
    );
    expect(people).toHaveValue("sara");
    expect(sentAudience()).toBeUndefined();
  });

  it("keeps the form and its warning when Google stays down after a save", async () => {
    client.setDefaultOptions({ queries: { retry: false } });
    backend
      .mockResolvedValueOnce(Response.json(SAVED))
      .mockResolvedValueOnce(Response.json(SAVED))
      .mockRejectedValue(new TypeError("offline"));
    openMenu();
    choose("Change access");
    await screen.findByRole("radio", { name: "Only me" });
    press("Save");

    await waitFor(() =>
      expect(client.getQueryState(wikiKeys.page("plan"))?.status).toBe("error"),
    );
    expect(screen.getByRole("alert")).toHaveTextContent(
      "may be partly updated",
    );
  });

  it("points to Google Drive when the file was given away while it was open", async () => {
    backend.mockResolvedValueOnce(Response.json(openTo("omar@example.test")));
    openMenu();
    choose("Change access");
    await screen.findByRole("textbox", { name: "People" });

    answerWith({
      ...SAVED,
      access: {
        ...SAVED.access,
        "can_be_changed": false,
        "has_other_access": true,
      },
    });
    press("Save");

    await expect(
      screen.findByRole("link", { name: "Open in Google Drive" }),
    ).resolves.toBeVisible();
    expect(sentAudience()).toBeUndefined();
  });

  it("checks access again when a failed save is retried", async () => {
    answerSavesWith(Promise.resolve(Response.json({}, { status: 429 })));
    openMenu();
    choose("Change access");
    await screen.findByRole("radio", { name: "Only me" });
    press("Save");
    await screen.findByRole("alert");

    answerWith(openTo("omar@example.test"));
    press("Save");

    await expect(
      screen.findByText(/nothing was saved this time/u),
    ).resolves.toBeVisible();
    expect(
      backend.mock.calls.filter(([{ method }]) => method === "PUT"),
    ).toHaveLength(1);
  });

  it("sends the publisher to Google Drive when the wiki cannot change access", async () => {
    backend.mockResolvedValue(
      Response.json({
        ...SAVED,
        access: {
          ...SAVED.access,
          "can_be_changed": false,
          "has_other_access": true,
        },
      }),
    );
    openMenu();
    choose("Change access");

    await expect(
      screen.findByRole("link", { name: "Open in Google Drive" }),
    ).resolves.toHaveAttribute(
      "href",
      "https://drive.google.com/file/d/plan/view",
    );
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  });

  it("renames the file and explains a rename the wiki refuses", async () => {
    const failed = vi.spyOn(toast, "error");
    backend.mockResolvedValue(Response.json({}, { status: 404 }));
    client.setQueryData<VisiblePages>(wikiKeys.pages, {
      leavesOutOlderPages: false,
      pages: [],
    });
    openMenu();
    choose("Rename");
    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "Final plan" },
    });
    press("Rename");

    await waitFor(() =>
      expect(failed).toHaveBeenCalledWith(
        expect.stringContaining("Check it in Google Drive"),
      ),
    );
    const [request] = backend.mock.calls[0] ?? [];
    expect(client.getQueryState(wikiKeys.pages)?.isInvalidated).toBe(true);
    expect(request?.method).toBe("PATCH");
    expect(request?.url).toMatch(/\/files\/plan\/rename$/u);
    await expect(request?.json()).resolves.toEqual({ name: "Final plan" });
  });

  it("deletes only after a confirmation and refreshes the list", async () => {
    backend.mockResolvedValue(new Response(null, { status: 204 }));
    const onDeleted = vi.fn<() => void>();
    client.setQueryData<VisiblePages>(wikiKeys.pages, {
      leavesOutOlderPages: false,
      pages: [
        {
          ...PAGE,
          isMine: true,
          modifiedTime: null,
          owner: { email: "owner@example.test", name: "Owner" },
        },
      ],
    });
    openMenu(PAGE, onDeleted);
    choose("Delete");
    expect(backend).not.toHaveBeenCalled();

    press("Delete");

    await waitFor(() => expect(onDeleted).toHaveBeenCalledOnce());
    const [request] = backend.mock.calls[0] ?? [];
    expect(request?.method).toBe("DELETE");
    expect(request?.url).toMatch(/\/files\/plan$/u);
    expect(client.getQueryState(wikiKeys.pages)?.isInvalidated).toBe(true);
  });
});
