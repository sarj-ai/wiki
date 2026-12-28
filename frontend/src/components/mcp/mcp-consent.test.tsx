import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { McpConsentCommand } from "@/lib/mcp-consent-client";

import { McpConsent } from "./mcp-consent";

function maybeRole(
  container: HTMLElement,
  role: string,
  options?: { name: string },
): HTMLElement | null {
  return (
    [...container.querySelectorAll<HTMLElement>("button, [role]")].find(
      (element) => {
        const actual =
          element.getAttribute("role") ??
          (element.tagName === "BUTTON" ? "button" : null);
        return (
          actual === role &&
          (options === undefined || element.textContent.trim() === options.name)
        );
      },
    ) ?? null
  );
}

function findRole(
  container: HTMLElement,
  role: string,
  options?: { name: string },
): HTMLElement {
  const element = maybeRole(container, role, options);
  if (element === null)
    throw new Error(`Missing ${role}: ${options?.name ?? ""}`);
  return element;
}

describe("McpConsent", () => {
  let container: HTMLDivElement;
  let root: Root;
  const onDecision =
    vi.fn<(decision: McpConsentCommand) => Promise<"approved" | "denied">>();
  const onRecover =
    vi.fn<() => Promise<"approved" | "denied" | "expired" | "pending">>();

  beforeEach(() => {
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
    onDecision.mockReset().mockResolvedValue("approved");
    onRecover.mockReset().mockResolvedValue("pending");
  });

  afterEach(() => {
    flushSync(() => root.unmount());
    container.remove();
  });

  function render(requestsTransform = true, requestsPublish = false) {
    flushSync(() =>
      root.render(
        <McpConsent
          accountEmail="person@example.com"
          clientName='<img src=x onerror="alert(1)">'
          onDecision={onDecision}
          onRecover={onRecover}
          requestsPublish={requestsPublish}
          requestsTransform={requestsTransform}
        />,
      ),
    );
  }

  function click(name: string) {
    findRole(container, "button", { name }).click();
  }

  it("defaults to read access and escapes the requesting app name", async () => {
    render();
    expect(findRole(container, "checkbox")).not.toBeChecked();
    expect(container.querySelector("img")).toBeNull();
    expect(container).toHaveTextContent('<img src=x onerror="alert(1)">');
    click("Allow read access");
    await vi.waitFor(() =>
      expect(onDecision).toHaveBeenCalledExactlyOnceWith("approve_read"),
    );
    await vi.waitFor(() =>
      expect(findRole(container, "status")).toHaveTextContent(
        "No document has been changed",
      ),
    );
  });

  it("requires explicit editing opt-in and names that permission on approval", async () => {
    render();
    flushSync(() => findRole(container, "checkbox").click());
    click("Allow read and edit access");
    await vi.waitFor(() =>
      expect(onDecision).toHaveBeenCalledExactlyOnceWith("approve_transform"),
    );
  });

  it.each([
    { checks: [0], command: "approve_transform", label: "read and edit" },
    { checks: [1], command: "approve_publish", label: "read and publish" },
    {
      checks: [0, 1],
      command: "approve_transform_and_publish",
      label: "read, edit and publish",
    },
  ])(
    "grants $command only for the boxes that were checked",
    async ({ checks, command, label }) => {
      const decided = Promise.withResolvers<McpConsentCommand>();
      onDecision.mockImplementation(async (decision) => {
        decided.resolve(decision);
        await decided.promise;
        return "approved";
      });
      render(true, true);
      const boxes = [
        ...container.querySelectorAll<HTMLElement>('[role="checkbox"]'),
      ];
      expect(boxes).toHaveLength(2);
      for (const box of boxes) expect(box).not.toBeChecked();
      for (const index of checks) flushSync(() => boxes[index]?.click());
      click(`Allow ${label} access`);
      await expect(decided.promise).resolves.toBe(command);
      expect(onDecision).toHaveBeenCalledOnce();
    },
  );

  it("does not offer editing when the app requested only reading", () => {
    render(false);
    expect(maybeRole(container, "checkbox")).toBeNull();
    expect(
      findRole(container, "button", { name: "Allow read access" }),
    ).toBeEnabled();
  });

  it("blocks double-clicks and competing decisions before React rerenders", async () => {
    render();
    click("Allow read access");
    click("Allow read access");
    click("Deny");
    expect(onDecision).toHaveBeenCalledOnce();
    await vi.waitFor(() =>
      expect(findRole(container, "button", { name: "Deny" })).toBeDisabled(),
    );
  });

  it("never includes editing approval in a denial", async () => {
    onDecision.mockResolvedValue("denied");
    render();
    flushSync(() => findRole(container, "checkbox").click());
    click("Deny");
    await vi.waitFor(() =>
      expect(onDecision).toHaveBeenCalledExactlyOnceWith("deny"),
    );
    await vi.waitFor(() =>
      expect(findRole(container, "status")).toHaveTextContent("Access denied"),
    );
  });

  it("keeps approval locked after an uncertain result until pending is confirmed", async () => {
    onDecision.mockRejectedValueOnce(new Error("network"));
    render();
    click("Allow read access");
    await vi.waitFor(() =>
      expect(findRole(container, "alert")).toHaveTextContent(
        "could not confirm",
      ),
    );
    expect(
      findRole(container, "button", { name: "Allow read access" }),
    ).toBeDisabled();
    click("Check status");
    click("Check status");
    expect(onRecover).toHaveBeenCalledOnce();
    await vi.waitFor(() =>
      expect(
        findRole(container, "button", { name: "Allow read access" }),
      ).toBeEnabled(),
    );
    click("Allow read access");
    await vi.waitFor(() => expect(onDecision).toHaveBeenCalledTimes(2));
  });

  it.each(["approved", "denied", "expired"] as const)(
    "does not retry a recovered %s decision",
    async (status) => {
      onDecision.mockRejectedValueOnce(new Error("network"));
      onRecover.mockResolvedValue(status);
      render();
      click("Allow read access");
      await vi.waitFor(() =>
        expect(findRole(container, "alert")).toBeInTheDocument(),
      );
      click("Check status");
      await vi.waitFor(() =>
        expect(
          maybeRole(container, "button", { name: "Check status" }),
        ).toBeNull(),
      );
      expect(
        findRole(container, "button", { name: "Allow read access" }),
      ).toBeDisabled();
      expect(onDecision).toHaveBeenCalledOnce();
    },
  );
});
