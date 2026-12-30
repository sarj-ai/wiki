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
    groups: [],
    hasOtherAccess: false,
    organization: false,
    people: [],
  },
  id: "plan",
  title: "Plan",
};
const SARA = {
  email: "sara@example.test",
  "can_change_role": true,
  "is_outside_organization": false,
  kind: "person",
  name: "Sara",
  "permission_id": "sara",
  role: "comment",
};
const OMAR = {
  ...SARA,
  email: "omar@example.test",
  name: "Omar",
  "permission_id": "omar",
  role: "edit",
};
const PUBLIC_LINK = {
  audience: "anyone_with_link",
  domain: null,
  "permission_id": "public",
  role: "view",
};

function sharedWith(...peopleAndGroups: object[]) {
  return {
    "can_be_changed": true,
    "opened_outside": [],
    organization: null,
    owner: { email: "owner@example.test", name: "Owner" },
    "people_and_groups": peopleAndGroups,
  };
}

function choose(name: string) {
  fireEvent.click(screen.getByRole("menuitem", { name }));
}

function press(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}

function answerWith(
  sharingNow: object,
  save: () => Promise<Response> | Response = () => Response.json(sharingNow),
) {
  backend.mockImplementation(async (request) =>
    request.method === "PATCH"
      ? await save()
      : await Promise.resolve(Response.json(sharingNow)),
  );
}

function savedChanges() {
  return backend.mock.calls
    .map(([request]) => request)
    .filter(({ method }) => method === "PATCH");
}

async function openAccess() {
  choose("Change access");
  return await screen.findByRole("textbox", { name: "Add people or groups" });
}

function pickRole(select: string, role: string) {
  fireEvent.keyDown(screen.getByRole("combobox", { name: select }), {
    key: "Enter",
  });
  fireEvent.keyDown(screen.getByRole("option", { name: role }), {
    key: "Enter",
  });
}

class NoResizes {
  disconnect = vi.fn<() => void>();
  observe = vi.fn<() => void>();
  unobserve = vi.fn<() => void>();
}

describe("ArtifactMenu", () => {
  let client: QueryClient;

  beforeEach(() => {
    backend.mockReset();
    vi.stubGlobal("ResizeObserver", NoResizes);
    Element.prototype.scrollIntoView = vi.fn<() => void>();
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

  it("shows everyone Google Drive lets in, with their role", async () => {
    answerWith({
      ...sharedWith(SARA, OMAR),
      "opened_outside": [PUBLIC_LINK],
    });
    openMenu();
    await openAccess();

    expect(
      screen.getByRole("combobox", { name: "Role for Sara" }),
    ).toHaveTextContent("Commenter");
    expect(
      screen.getByRole("combobox", { name: "Role for Omar" }),
    ).toHaveTextContent("Editor");
    expect(
      screen.getByRole("region", { name: /Also open outside Sarj/u }),
    ).toHaveTextContent("Anyone with the linkViewer");
    expect(screen.queryByRole("combobox", { name: /Anyone/u })).toBeNull();
    expect(screen.getByText("Owner (you)")).toBeVisible();
    expect(
      screen.getByRole("radio", { name: "Only the people and groups listed" }),
    ).toBeChecked();
  });

  it("sends only what changed and leaves the rest alone", async () => {
    answerWith({
      ...sharedWith(SARA, OMAR),
      "opened_outside": [PUBLIC_LINK],
    });
    openMenu();
    fireEvent.change(await openAccess(), { target: { value: "huda" } });
    pickRole("Role for Sara", "Viewer");
    press("Remove Anyone with the link");
    fireEvent.click(screen.getByRole("radio", { name: "Everyone at Sarj" }));
    press("Save");

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const [request] = savedChanges();
    expect(request?.url).toMatch(/\/pages\/plan\/access$/u);
    await expect(request?.json()).resolves.toEqual({
      add: [{ email: "huda@example.test", role: "comment" }],
      "change_roles": [
        { "permission_id": "sara", role: "view", "shown_role": "comment" },
      ],
      "open_to_organization": "comment",
      remove: ["public"],
    });
  });

  it("lets a removal be undone", async () => {
    answerWith(sharedWith(SARA));
    openMenu();
    await openAccess();
    expect(screen.queryByRole("region")).toBeNull();
    press("Remove Sara");
    expect(screen.getByText("Removed when you save")).toBeVisible();
    press("Keep Sara");
    press("Save");

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(savedChanges()).toHaveLength(0);
  });

  it("offers no change to access the folder gives", async () => {
    const fromFolder = { "can_change_role": false, "comes_from_folder": true };
    answerWith({
      ...sharedWith({ ...SARA, ...fromFolder }),
      organization: {
        ...fromFolder,
        "permission_id": "everyone",
        role: "view",
      },
    });
    openMenu();
    await openAccess();

    expect(screen.getAllByText(/Shared through its folder/u)).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Remove Sara" })).toBeNull();
    expect(
      screen.getByRole("radio", { name: "Everyone at Sarj" }),
    ).toBeDisabled();
  });

  it("shows the role someone was given while the form was open", async () => {
    answerWith(sharedWith(SARA));
    openMenu();
    fireEvent.change(await openAccess(), { target: { value: "omar" } });
    answerWith(sharedWith(SARA, OMAR), () =>
      Response.json({}, { status: 412 }),
    );
    press("Save");

    await expect(
      screen.findByRole("combobox", { name: "Role for Omar" }),
    ).resolves.toHaveTextContent("Editor");
    expect(screen.getByRole("alert")).toHaveTextContent(
      /Nothing was saved.*Some of your choices were dropped/u,
    );
    expect(screen.queryByText("Added when you save")).toBeNull();
  });

  it("closes without saving when nothing changed", async () => {
    answerWith(sharedWith(SARA));
    openMenu();
    await openAccess();
    press("Save");

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(savedChanges()).toHaveLength(0);
  });

  it("keeps what was typed when Google refuses an address", async () => {
    answerWith(sharedWith(SARA), () => Response.json({}, { status: 400 }));
    openMenu();
    fireEvent.change(await openAccess(), { target: { value: "ghost" } });
    press("Add");
    expect(screen.getByText("Added when you save")).toBeVisible();
    press("Save");

    await expect(screen.findByRole("alert")).resolves.toHaveTextContent(
      "Google refused",
    );
    expect(screen.getByText("ghost@example.test")).toBeVisible();
  });

  it("shows what Google has after a save stops halfway", async () => {
    answerWith(sharedWith(SARA));
    openMenu();
    fireEvent.change(await openAccess(), { target: { value: "omar, huda" } });
    answerWith(sharedWith(SARA, { ...OMAR, role: "comment" }), () =>
      Response.json({}, { status: 502 }),
    );
    press("Save");

    await expect(
      screen.findByRole("combobox", { name: "Role for Omar" }),
    ).resolves.toBeVisible();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "may be partly updated",
    );
    expect(screen.getByText("huda@example.test")).toBeVisible();
    expect(screen.getAllByText("Added when you save")).toHaveLength(1);
  });

  it("stays open while saving, so a failure is never missed", async () => {
    const save = Promise.withResolvers<Response>();
    answerWith(sharedWith(SARA), async () => await save.promise);
    openMenu();
    await openAccess();
    press("Remove Sara");
    press("Save");
    await expect(screen.findByText("Saving…")).resolves.toBeVisible();

    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    save.resolve(Response.json({}, { status: 502 }));

    await expect(screen.findByRole("alert")).resolves.toHaveTextContent(
      "may be partly updated",
    );
  });

  it("keeps the form and its warning when Google stays down after a save", async () => {
    client.setDefaultOptions({ queries: { retry: false } });
    answerWith(sharedWith(SARA));
    openMenu();
    await openAccess();
    backend.mockRejectedValue(new TypeError("offline"));
    press("Remove Sara");
    press("Save");

    await waitFor(() =>
      expect(client.getQueryState(wikiKeys.pageSharing("plan"))?.status).toBe(
        "error",
      ),
    );
    expect(screen.getByRole("alert")).toHaveTextContent(
      "may be partly updated",
    );
    expect(screen.getByRole("button", { name: "Save" })).toBeEnabled();
  });

  it("asks Google again each time it opens", async () => {
    answerWith(sharedWith(SARA));
    openMenu();
    await openAccess();
    press("Cancel");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    answerWith(sharedWith(OMAR));
    fireEvent.keyDown(screen.getByRole("button", { name: /Actions for/u }), {
      key: "Enter",
    });
    await openAccess();

    expect(screen.queryByText("Sara")).toBeNull();
    expect(screen.getByText("Omar")).toBeVisible();
  });

  it("sends the publisher to Google Drive when the wiki cannot change access", async () => {
    answerWith({ "can_be_changed": false });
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
