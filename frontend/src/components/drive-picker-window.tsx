"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  drivePickerChannel,
  type DrivePickerRequest,
} from "@/lib/drive-picker-channel";
import { loadDrivePickerApis, pickDriveItem } from "@/lib/google-drive-picker";

type PickerApis = Awaited<ReturnType<typeof loadDrivePickerApis>>;
interface Connection {
  channel: ReturnType<typeof drivePickerChannel>;
  lifetime: AbortController;
  request: DrivePickerRequest;
}

export function DrivePickerWindow() {
  const [connection, setConnection] = useState<Connection>();
  const [apis, setApis] = useState<PickerApis>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => {
    const nonce = window.location.hash.slice(1);
    if (!/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/u.test(nonce)) return;
    const channel = drivePickerChannel(nonce);
    const lifetime = new AbortController();
    const cancelled = () => {
      if (!lifetime.signal.aborted) channel.send({ kind: "cancelled" });
    };
    const timeout = window.setTimeout(() => {
      setMessage("This Google Drive window is no longer linked to Wiki.");
    }, 15_000);
    let configured = false;
    channel.onMessage((next) => {
      if (next.kind === "configure" && !configured) {
        configured = true;
        window.clearTimeout(timeout);
        setConnection({ channel, lifetime, request: next.request });
        void (async () => {
          const loaded = await loadDrivePickerApis();
          if (!lifetime.signal.aborted) setApis(loaded);
        })().catch(() => {
          if (!lifetime.signal.aborted)
            setMessage(
              "Google Drive could not load. Close this window and try again from Wiki.",
            );
        });
        return;
      }
      if (next.kind === "stop") {
        lifetime.abort();
        channel.close();
        window.close();
      }
    });
    window.addEventListener("pagehide", cancelled);
    channel.send({ kind: "ready" });
    return () => {
      lifetime.abort();
      channel.close();
      window.clearTimeout(timeout);
      window.removeEventListener("pagehide", cancelled);
    };
  }, []);

  const begin = async () => {
    if (!connection || !apis || busy) return;
    const { channel, lifetime, request } = connection;
    setBusy(true);
    setMessage("");
    try {
      const fileId = await pickDriveItem(apis, request, lifetime.signal);
      if (lifetime.signal.aborted) return;
      channel.send(
        fileId === null ? { kind: "cancelled" } : { fileId, kind: "selected" },
      );
      window.close();
    } catch (error: unknown) {
      if (lifetime.signal.aborted) return;
      setMessage(
        error instanceof Error ? error.message : "Google Drive access failed.",
      );
      setBusy(false);
    }
  };

  return (
    <main className="bg-background flex min-h-svh items-center justify-center p-6">
      <div className="flex w-full max-w-md flex-col gap-4">
        <h1 className="text-xl font-semibold">Google Drive access</h1>
        <p className="text-muted-foreground text-sm">
          {connection
            ? "Use the same Google account as Wiki and select the requested item."
            : "Start by choosing a Drive action in Wiki."}
        </p>
        {message ? <output className="text-sm">{message}</output> : null}
        <div className="flex flex-wrap gap-2">
          <Button disabled={!apis || busy} onClick={begin}>
            {busy ? "Waiting for Google Drive…" : "Open Google Picker"}
          </Button>
          <Button
            onClick={() => {
              window.close();
            }}
            variant="outline"
          >
            Cancel
          </Button>
        </div>
      </div>
    </main>
  );
}
