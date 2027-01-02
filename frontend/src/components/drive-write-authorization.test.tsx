import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { openDrivePickerWindow } from "@/lib/drive-picker-channel";
import type { DriveAccess } from "@/lib/wiki-api";

import {
  DriveWriteAuthorization,
  useDriveWriteAuthorization,
} from "./drive-write-authorization";

const ACCESS: DriveAccess = {
  "app_id": "123",
  authorized: false,
  "client_id": "picker-client",
  "developer_key": "picker-key",
  "login_hint": "wiki-user@example.test",
};

function WriteButton({
  complete,
  fail,
}: {
  readonly complete: () => void;
  readonly fail: (error: unknown) => void;
}) {
  const authorize = useDriveWriteAuthorization();
  const write = async () => {
    if (!authorize) throw new Error("The Wiki write provider is missing.");
    try {
      await authorize([{ fileId: "folder" }], new AbortController().signal);
      complete();
    } catch (error: unknown) {
      fail(error);
    }
  };
  return (
    <button type="button" onClick={write}>
      Run Drive write
    </button>
  );
}

function renderWrite({
  initiallyAuthorized = false,
  picked = true,
  verified = true,
} = {}) {
  const complete = vi.fn<() => void>();
  const fail = vi.fn<(error: unknown) => void>();
  const check = vi
    .fn<(fileId: string, signal: AbortSignal) => Promise<DriveAccess>>()
    .mockResolvedValueOnce(initiallyAuthorized ? { authorized: true } : ACCESS)
    .mockResolvedValue(verified ? { authorized: true } : ACCESS);
  const picker = vi
    .fn<typeof openDrivePickerWindow>()
    .mockResolvedValue(picked);
  render(
    <DriveWriteAuthorization checkAccess={check} launchPicker={picker}>
      <WriteButton complete={complete} fail={fail} />
    </DriveWriteAuthorization>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Run Drive write" }));
  return { check, complete, fail, picker };
}

describe("Wiki Drive write authorization", () => {
  it("preserves writes for an already authorized or legacy account", async () => {
    const { check, complete, picker } = renderWrite({
      initiallyAuthorized: true,
    });
    await waitFor(() => {
      expect(complete).toHaveBeenCalledOnce();
    });
    expect(check).toHaveBeenCalledOnce();
    expect(picker).not.toHaveBeenCalled();
  });

  it("opens Picker only on explicit interaction and rechecks before authorizing the write", async () => {
    const { check, complete, fail, picker } = renderWrite();
    const open = await screen.findByRole("button", {
      name: "Open Google Drive window",
    });
    expect(complete).not.toHaveBeenCalled();
    expect(picker).not.toHaveBeenCalled();
    fireEvent.click(open);
    await waitFor(() => {
      expect(complete).toHaveBeenCalledOnce();
    });
    expect(check.mock.calls.map(([fileId]) => fileId)).toEqual([
      "folder",
      "folder",
    ]);
    expect(fail).not.toHaveBeenCalled();
  });

  it("does not authorize a write when backend access stays denied", async () => {
    const { complete, fail } = renderWrite({ verified: false });
    fireEvent.click(
      await screen.findByRole("button", { name: "Open Google Drive window" }),
    );
    await waitFor(() => {
      expect(fail).toHaveBeenCalledWith(expect.any(Error));
    });
    expect(complete).not.toHaveBeenCalled();
  });

  it("does not recheck access or write when the picker is cancelled", async () => {
    const { check, complete, fail } = renderWrite({ picked: false });
    fireEvent.click(
      await screen.findByRole("button", { name: "Open Google Drive window" }),
    );
    await waitFor(() => {
      expect(fail).toHaveBeenCalledWith(expect.any(Error));
    });
    expect(check).toHaveBeenCalledOnce();
    expect(complete).not.toHaveBeenCalled();
  });
});
