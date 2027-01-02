import * as z from "zod";

const NonEmptyStringSchema = z.string().min(1).max(320);
const DriveFileIdSchema = z
  .string()
  .regex(/^[\w-]{1,256}$/u)
  .brand<"GoogleDriveFileId">();
const DrivePickerRequestSchema = z.strictObject({
  appId: z
    .string()
    .regex(/^\d{1,32}$/u)
    .brand<"GoogleCloudProjectNumber">(),
  clientId: NonEmptyStringSchema.brand<"GoogleOAuthClientId">(),
  developerKey: NonEmptyStringSchema,
  fileId: DriveFileIdSchema,
  loginHint: NonEmptyStringSchema,
});

export type DrivePickerRequest = z.input<typeof DrivePickerRequestSchema>;

const DrivePickerMessageSchema = z.discriminatedUnion("kind", [
  z.strictObject({ kind: z.literal("ready") }),
  z.strictObject({ kind: z.literal("cancelled") }),
  z.strictObject({ kind: z.literal("stop") }),
  z.strictObject({
    kind: z.literal("configure"),
    request: DrivePickerRequestSchema,
  }),
  z.strictObject({ kind: z.literal("selected"), fileId: DriveFileIdSchema }),
]);

export function drivePickerChannel(nonce: string) {
  const channel = new BroadcastChannel(`wiki-drive-picker-${nonce}`);
  const send: (message: z.input<typeof DrivePickerMessageSchema>) => void =
    channel.postMessage.bind(channel);
  return {
    close: () => {
      channel.close();
    },
    onMessage: (
      handler: (message: z.output<typeof DrivePickerMessageSchema>) => void,
    ) => {
      channel.addEventListener("message", (event: MessageEvent<unknown>) => {
        const parsed = DrivePickerMessageSchema.safeParse(event.data);
        if (parsed.success) handler(parsed.data);
      });
    },
    send,
  };
}

export async function openDrivePickerWindow(
  request: DrivePickerRequest,
  signal: AbortSignal,
): Promise<boolean> {
  return await new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const nonce = crypto.randomUUID();
    const channel = drivePickerChannel(nonce);
    const finish = (result: boolean | Error) => {
      window.clearTimeout(startupTimeout);
      window.clearTimeout(selectionTimeout);
      signal.removeEventListener("abort", abort);
      window.removeEventListener("pagehide", abort);
      channel.close();
      if (result instanceof Error) reject(result);
      else resolve(result);
    };
    const abort = () => {
      channel.send({ kind: "stop" });
      finish(new Error("Google Drive access was cancelled."));
    };
    const startupTimeout = window.setTimeout(() => {
      finish(
        new Error(
          "The Google Drive window did not connect. Please open it again.",
        ),
      );
    }, 15_000);
    const selectionTimeout = window.setTimeout(() => {
      channel.send({ kind: "stop" });
      finish(new Error("Google Drive access timed out. Please try again."));
    }, 180_000);
    signal.addEventListener("abort", abort, { once: true });
    window.addEventListener("pagehide", abort, { once: true });
    channel.onMessage((message) => {
      if (message.kind === "ready") {
        window.clearTimeout(startupTimeout);
        channel.send({ kind: "configure", request });
      } else if (message.kind === "cancelled") {
        finish(false);
      } else if (message.kind === "selected") {
        finish(
          message.fileId === request.fileId
            ? true
            : new Error("Select the requested item in Google Drive."),
        );
      }
    });
    const popup = window.open(
      `/drive-picker#${nonce}`,
      "_blank",
      "popup,width=820,height=640",
    );
    if (!popup) {
      finish(
        new Error("Allow pop-ups for Wiki to open the Google Drive window."),
      );
    }
  });
}
