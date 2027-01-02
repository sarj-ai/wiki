import { describe, expect, it, vi } from "vitest";

import { pickDriveItem } from "@/lib/google-drive-picker";

const ITEM = {
  appId: "123",
  clientId: "picker-client",
  developerKey: "picker-key",
  fileId: "expected-file",
  loginHint: "wiki-user@example.test",
};
const DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file";

function fakeGoogle() {
  const setFileIds = vi.fn<(id: string) => void>();
  const build = vi.fn<() => void>();
  const dispose = vi.fn<() => void>();
  const callbacks: {
    oauth?: Parameters<
      Parameters<typeof pickDriveItem>[0]["oauth"]["initTokenClient"]
    >[0];
    picker?: (response: unknown) => void;
  } = {};
  const google: Parameters<typeof pickDriveItem>[0] = {
    oauth: {
      initTokenClient: (options) => {
        callbacks.oauth = options;
        return { requestAccessToken: vi.fn<() => void>() };
      },
    },
    picker: {
      Action: { CANCEL: "cancel", ERROR: "error", PICKED: "picked" },
      DocsView: class {
        setFileIds(id: string) {
          setFileIds(id);
          return this;
        }
        setIncludeFolders() {
          return this;
        }
        setMode() {
          return this;
        }
        setSelectFolderEnabled() {
          return this;
        }
      },
      DocsViewMode: { LIST: "list" },
      PickerBuilder: class {
        addView() {
          return this;
        }
        build() {
          build();
          return { dispose, setVisible: vi.fn<(visible: boolean) => void>() };
        }
        setAppId() {
          return this;
        }
        setCallback(callback: (response: unknown) => void) {
          callbacks.picker = callback;
          return this;
        }
        setDeveloperKey() {
          return this;
        }
        setOAuthToken() {
          return this;
        }
        setOrigin() {
          return this;
        }
      },
    },
  };
  return { build, callbacks, dispose, google, setFileIds };
}

describe("Google Drive Picker", () => {
  it("declines broader grants before building a picker", async () => {
    const { build, callbacks, google } = fakeGoogle();
    const result = pickDriveItem(google, ITEM, new AbortController().signal);
    expect(callbacks.oauth).toMatchObject({
      "include_granted_scopes": false,
      "login_hint": ITEM.loginHint,
      scope: DRIVE_FILE_SCOPE,
    });
    callbacks.oauth?.callback({
      "access_token": "test-access-token",
      scope: `${DRIVE_FILE_SCOPE} https://www.googleapis.com/auth/drive.readonly`,
    });
    await expect(result).rejects.toThrow("requested per-file access");
    expect(build).not.toHaveBeenCalled();
  });

  it.each([
    { action: "picked", docs: [{ id: ITEM.fileId }], expected: ITEM.fileId },
    { action: "cancel", docs: undefined, expected: null },
  ])(
    "returns a verified selection or cancellation for $action",
    async ({ action, docs, expected }) => {
      const { callbacks, dispose, google, setFileIds } = fakeGoogle();
      const result = pickDriveItem(google, ITEM, new AbortController().signal);
      callbacks.oauth?.callback({
        "access_token": "test-access-token",
        scope: ` ${DRIVE_FILE_SCOPE}  ${DRIVE_FILE_SCOPE} `,
      });
      callbacks.picker?.({ action, docs });
      await expect(result).resolves.toBe(expected);
      expect(setFileIds).toHaveBeenCalledWith(ITEM.fileId);
      expect(dispose).toHaveBeenCalledOnce();
    },
  );

  it("rejects a different item", async () => {
    const { callbacks, google } = fakeGoogle();
    const result = pickDriveItem(google, ITEM, new AbortController().signal);
    callbacks.oauth?.callback({
      "access_token": "test-access-token",
      scope: DRIVE_FILE_SCOPE,
    });
    callbacks.picker?.({ action: "picked", docs: [{ id: "different-file" }] });
    await expect(result).rejects.toThrow("Select the item requested by Wiki");
  });
});
