"use client";

import { createContext, use, useEffect, useRef, useState } from "react";

import { getDriveAccessAction } from "@/app/actions/wiki-actions";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { runAction } from "@/lib/action-client";
import { ApiError } from "@/lib/api-error";
import { captureBrowserSession } from "@/lib/browser-session";
import {
  type DrivePickerRequest,
  openDrivePickerWindow,
} from "@/lib/drive-picker-channel";

interface DriveWriteTarget {
  fileId: string;
  name?: string | undefined;
}

type DriveWriteTargets = readonly [
  DriveWriteTarget,
  (DriveWriteTarget | undefined)?,
];

type AuthorizeDriveWrite = (
  targets: DriveWriteTargets,
  signal: AbortSignal,
) => Promise<void>;

interface PendingGrant {
  cancel: () => void;
  complete: () => void;
  name: string | undefined;
  request: DrivePickerRequest;
  signal: AbortSignal;
}

const DriveWriteContext = createContext<AuthorizeDriveWrite | null>(null);
DriveWriteContext.displayName = "DriveWriteContext";

export function useDriveWriteAuthorization() {
  return use(DriveWriteContext);
}

async function readDriveAccess(fileId: string, signal: AbortSignal) {
  try {
    return await runAction(
      async () => await getDriveAccessAction(fileId),
      signal,
    );
  } catch (error: unknown) {
    if (error instanceof ApiError && error.status === 503) {
      throw new Error(
        "Google Drive access is unavailable. Please try again later.",
        { cause: error },
      );
    }
    throw error;
  }
}

export function DriveWriteAuthorization({
  children,
  checkAccess = readDriveAccess,
  launchPicker = openDrivePickerWindow,
}: {
  readonly children: React.ReactNode;
  readonly checkAccess?: typeof readDriveAccess;
  readonly launchPicker?: typeof openDrivePickerWindow;
}) {
  const [pendingGrant, setPendingGrant] = useState<PendingGrant | null>(null);
  const activeGrant = useRef<PendingGrant | null>(null);
  const lifetime = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    lifetime.current = controller;
    return () => {
      controller.abort();
    };
  }, []);

  const [authorize] = useState<AuthorizeDriveWrite>(
    (): AuthorizeDriveWrite =>
      async ([first, second], mutationSignal) => {
        const controller = lifetime.current;
        if (!controller)
          throw new Error("Wiki was not ready to check Google Drive access.");
        const providerSignal = controller.signal;
        const signal = AbortSignal.any([
          captureBrowserSession(),
          mutationSignal,
          providerSignal,
        ]);

        async function checkTarget({
          fileId,
          name,
        }: DriveWriteTarget): Promise<void> {
          if (fileId === "root") return;
          const access = await checkAccess(fileId, signal);
          if (!access.authorized) {
            const {
              "app_id": appId,
              "client_id": clientId,
              "developer_key": developerKey,
              "login_hint": loginHint,
            } = access;
            if (!appId || !clientId || !developerKey || !loginHint) {
              throw new Error(
                "Google Drive access is unavailable. Please try again later.",
              );
            }
            await new Promise<void>((resolve, reject) => {
              signal.throwIfAborted();
              if (activeGrant.current) {
                reject(
                  new Error(
                    "Finish the current Google Drive access request first.",
                  ),
                );
                return;
              }
              const finish = () => {
                if (activeGrant.current !== grant) return;
                activeGrant.current = null;
                signal.removeEventListener("abort", abort);
                if (!providerSignal.aborted) setPendingGrant(null);
              };
              const abort = () => {
                finish();
                reject(new Error("Google Drive access was cancelled."));
              };
              const grant: PendingGrant = {
                cancel: abort,
                complete: () => {
                  finish();
                  resolve();
                },
                name,
                request: { appId, clientId, developerKey, fileId, loginHint },
                signal,
              };
              activeGrant.current = grant;
              signal.addEventListener("abort", abort, { once: true });
              setPendingGrant(grant);
            });
            const confirmed = await checkAccess(fileId, signal);
            if (!confirmed.authorized) {
              throw new Error(
                "Wiki could not confirm access. Select the requested item with the Google account you use for Wiki.",
              );
            }
          }
        }

        await checkTarget(first);
        if (second && second.fileId !== first.fileId) await checkTarget(second);
        signal.throwIfAborted();
      },
  );

  return (
    <DriveWriteContext value={authorize}>
      {children}
      {pendingGrant ? (
        <DriveGrantDialog
          key={pendingGrant.request.fileId}
          grant={pendingGrant}
          launchPicker={launchPicker}
        />
      ) : null}
    </DriveWriteContext>
  );
}

function DriveGrantDialog({
  grant,
  launchPicker,
}: {
  readonly grant: PendingGrant;
  readonly launchPicker: typeof openDrivePickerWindow;
}) {
  const [attempt, setAttempt] = useState<AbortController | null>(null);
  const [error, setError] = useState("");
  const cancel = () => {
    attempt?.abort();
    grant.cancel();
  };

  const openPicker = async () => {
    if (attempt) return;
    setError("");
    const controller = new AbortController();
    setAttempt(controller);
    const signal = AbortSignal.any([controller.signal, grant.signal]);
    try {
      const selected = await launchPicker(grant.request, signal);
      if (signal.aborted) return;
      if (selected) grant.complete();
      else grant.cancel();
    } catch (error_: unknown) {
      if (signal.aborted) return;
      setError(
        error_ instanceof Error
          ? error_.message
          : "Google Drive access failed.",
      );
      setAttempt(null);
    }
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) cancel();
      }}
    >
      <DialogContent showCloseButton={false}>
        <DialogHeader>
          <DialogTitle>Allow access in Google Drive</DialogTitle>
          <DialogDescription>
            {grant.name
              ? `Select “${grant.name}” in Google Picker to allow this Wiki action.`
              : "Select the requested item in Google Picker to allow this Wiki action."}
          </DialogDescription>
        </DialogHeader>
        {error ? <output className="text-sm">{error}</output> : null}
        <DialogFooter>
          <Button onClick={cancel} variant="outline">
            Cancel
          </Button>
          <Button disabled={attempt !== null} onClick={openPicker}>
            {attempt ? "Waiting for Google Drive…" : "Open Google Drive window"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
