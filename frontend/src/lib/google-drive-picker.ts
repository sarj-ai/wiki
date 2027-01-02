import * as z from "zod";

import type { DrivePickerRequest } from "@/lib/drive-picker-channel";

const DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file";
const GOOGLE_API_SCRIPT = "https://apis.google.com/js/api.js";
const GOOGLE_IDENTITY_SCRIPT = "https://accounts.google.com/gsi/client";

const TokenResponseSchema = z.object({
  "access_token": z.string(),
  scope: z.string(),
});
const PickerSelectionSchema = z.object({
  action: z.string(),
  docs: z.array(z.object({ id: z.string() })).optional(),
});

interface TokenConfig {
  callback: (response: unknown) => void;
  "client_id": string;
  "error_callback": (error: { type: string }) => void;
  "include_granted_scopes": false;
  "login_hint": string;
  prompt: "";
  scope: string;
}

interface GoogleOauth {
  initTokenClient: (config: TokenConfig) => { requestAccessToken: () => void };
}

interface Picker {
  dispose: () => void;
  setVisible: (visible: boolean) => void;
}

interface DocsView {
  setFileIds: (fileId: string) => DocsView;
  setIncludeFolders: (enabled: boolean) => DocsView;
  setMode: (mode: string) => DocsView;
  setSelectFolderEnabled: (enabled: boolean) => DocsView;
}

interface PickerBuilder {
  addView: (view: DocsView) => PickerBuilder;
  build: () => Picker;
  setAppId: (appId: string) => PickerBuilder;
  setCallback: (callback: (response: unknown) => void) => PickerBuilder;
  setDeveloperKey: (key: string) => PickerBuilder;
  setOAuthToken: (token: string) => PickerBuilder;
  setOrigin: (origin: string) => PickerBuilder;
}

interface PickerApi {
  Action: { CANCEL: string; ERROR: string; PICKED: string };
  DocsView: new () => DocsView;
  DocsViewMode: { LIST: string };
  PickerBuilder: new () => PickerBuilder;
}

interface PickerWindow extends Window {
  gapi?: {
    load: (
      library: string,
      callbacks: {
        callback: () => void;
        onerror: () => void;
        ontimeout: () => void;
        timeout: number;
      },
    ) => void;
  };
  google?: { accounts?: { oauth2?: GoogleOauth }; picker?: PickerApi };
}

interface PickerApis {
  oauth: GoogleOauth;
  picker: PickerApi;
}

let apis: Promise<PickerApis> | undefined;

function hasOnlyDriveFileAccess(scope: string): boolean {
  const scopes = new Set(scope.trim().split(/\s+/u));
  return scopes.size === 1 && scopes.has(DRIVE_FILE_SCOPE);
}

async function loadScript(src: string): Promise<void> {
  await new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    const unavailable = () => {
      window.clearTimeout(timeout);
      script.remove();
      reject(new Error("Google Drive could not load. Please try again."));
    };
    const timeout = window.setTimeout(unavailable, 10_000);
    script.src = src;
    script.async = true;
    script.addEventListener("error", unavailable, { once: true });
    script.addEventListener(
      "load",
      () => {
        window.clearTimeout(timeout);
        resolve();
      },
      { once: true },
    );
    document.head.append(script);
  });
}

export async function loadDrivePickerApis(): Promise<PickerApis> {
  apis ??= (async () => {
    const browser: PickerWindow = window;
    await Promise.all([
      browser.gapi ? undefined : loadScript(GOOGLE_API_SCRIPT),
      browser.google?.accounts?.oauth2
        ? undefined
        : loadScript(GOOGLE_IDENTITY_SCRIPT),
    ]);
    const gapi = browser.gapi;
    const oauth = browser.google?.accounts?.oauth2;
    const unavailable = new Error(
      "Google Drive could not load. Please try again.",
    );
    if (!gapi || !oauth) throw unavailable;

    if (!browser.google?.picker) {
      await new Promise<void>((resolve, reject) => {
        gapi.load("picker", {
          callback: resolve,
          onerror: () => {
            reject(unavailable);
          },
          ontimeout: () => {
            reject(unavailable);
          },
          timeout: 10_000,
        });
      });
    }
    const picker = browser.google?.picker;
    if (!picker) throw unavailable;
    return { oauth, picker };
  })().catch((error: unknown) => {
    apis = undefined;
    throw error;
  });
  return await apis;
}

export async function pickDriveItem(
  { oauth, picker }: PickerApis,
  request: DrivePickerRequest,
  signal: AbortSignal,
): Promise<null | string> {
  return await new Promise((resolve, reject) => {
    signal.throwIfAborted();
    let instance: Picker | undefined;
    let finished = false;
    const finish = (result: Error | null | string) => {
      if (finished) return;
      finished = true;
      signal.removeEventListener("abort", abort);
      instance?.dispose();
      if (result instanceof Error) reject(result);
      else resolve(result);
    };
    const abort = () => {
      finish(null);
    };
    signal.addEventListener("abort", abort, { once: true });
    const unavailable = new Error(
      "Google Drive could not open the picker. Please try again.",
    );

    try {
      oauth
        .initTokenClient({
          callback: (response) => {
            if (finished) return;
            const token = TokenResponseSchema.safeParse(response);
            if (
              !token.success ||
              !token.data["access_token"] ||
              !hasOnlyDriveFileAccess(token.data.scope)
            ) {
              finish(
                new Error(
                  "Google did not grant the requested per-file access. Select your Wiki account and try again.",
                ),
              );
              return;
            }
            try {
              const view = new picker.DocsView()
                .setMode(picker.DocsViewMode.LIST)
                .setIncludeFolders(true)
                .setSelectFolderEnabled(true)
                .setFileIds(request.fileId);
              instance = new picker.PickerBuilder()
                .addView(view)
                .setAppId(request.appId)
                .setDeveloperKey(request.developerKey)
                .setOAuthToken(token.data["access_token"])
                .setOrigin(window.location.origin)
                .setCallback((data) => {
                  const selected = PickerSelectionSchema.safeParse(data);
                  if (!selected.success) return;
                  const { action, docs } = selected.data;
                  if (action === picker.Action.CANCEL) {
                    finish(null);
                  } else if (action === picker.Action.ERROR) {
                    finish(unavailable);
                  } else if (action === picker.Action.PICKED) {
                    finish(
                      docs?.length === 1 && docs[0]?.id === request.fileId
                        ? request.fileId
                        : new Error("Select the item requested by Wiki."),
                    );
                  }
                })
                .build();
              instance.setVisible(true);
            } catch {
              finish(unavailable);
            }
          },
          "client_id": request.clientId,
          "error_callback": ({ type }) => {
            finish(
              new Error(
                type === "popup_failed_to_open"
                  ? "Allow Google pop-ups to continue."
                  : "Google authorization did not finish. Please try again.",
              ),
            );
          },
          "include_granted_scopes": false,
          "login_hint": request.loginHint,
          prompt: "",
          scope: DRIVE_FILE_SCOPE,
        })
        .requestAccessToken();
    } catch {
      finish(unavailable);
    }
  });
}
