"use client";

import { useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import type { McpConsentCommand } from "@/lib/mcp-consent-client";

type ConsentStatus = "approved" | "denied" | "expired" | "pending";
type DisplayStatus =
  | "approved-recovered"
  | "checking"
  | "submitting"
  | "unknown"
  | ConsentStatus;

interface McpConsentProps {
  accountEmail: string;
  clientName: string;
  initialStatus?: ConsentStatus;
  onDecision: (decision: McpConsentCommand) => Promise<"approved" | "denied">;
  onRecover: () => Promise<ConsentStatus>;
  readonly requestsPublish: boolean;
  requestsTransform: boolean;
}

type ApprovalCommand = Exclude<McpConsentCommand, "deny">;

const APPROVAL_LABELS: Readonly<Record<ApprovalCommand, string>> = {
  "approve_publish": "Allow read and publish access",
  "approve_read": "Allow read access",
  "approve_transform": "Allow read and edit access",
  "approve_transform_and_publish": "Allow read, edit and publish access",
};

const STATUS_COPY: Record<DisplayStatus, string> = {
  approved:
    "Access approved. Return to your app to finish connecting. No document has been changed.",
  "approved-recovered":
    "Access was approved, but the connection handoff was not confirmed. Start a new connection from your app. No document has been changed.",
  checking: "Checking your decision…",
  denied: "Access denied. This request cannot connect to Wiki.",
  expired: "This request expired. Start a new connection from your app.",
  pending: "You can disconnect this app later without signing out of Wiki.",
  submitting: "Saving your decision…",
  unknown:
    "We could not confirm your decision. Check its status before trying again.",
};

export function McpConsent({
  accountEmail,
  clientName,
  initialStatus = "pending",
  requestsPublish,
  requestsTransform,
  onDecision,
  onRecover,
}: McpConsentProps) {
  const headingId = useId();
  const [transformApproved, setTransformApproved] = useState(false);
  const [publishApproved, setPublishApproved] = useState(false);
  const [status, setStatus] = useState<DisplayStatus>(
    initialStatus === "approved" ? "approved-recovered" : initialStatus,
  );
  const phase = useRef<DisplayStatus>(status);
  const disabled = status !== "pending";
  const approval = approvalCommand({
    publish: requestsPublish && publishApproved,
    transform: requestsTransform && transformApproved,
  });

  function publish(next: DisplayStatus): void {
    phase.current = next;
    setStatus(next);
  }

  async function decide(command: McpConsentCommand): Promise<void> {
    if (phase.current !== "pending") return;
    publish("submitting");
    try {
      publish(await onDecision(command));
    } catch {
      publish("unknown");
    }
  }

  async function recover(): Promise<void> {
    if (phase.current !== "unknown") return;
    publish("checking");
    try {
      const confirmed = await onRecover();
      publish(confirmed === "approved" ? "approved-recovered" : confirmed);
    } catch {
      publish("unknown");
    }
  }

  return (
    <section
      aria-labelledby={headingId}
      className="bg-card text-card-foreground mx-auto w-full max-w-lg rounded-xl border p-6 sm:p-8"
    >
      <h1 className="text-2xl font-semibold" id={headingId}>
        Connect an app to Wiki
      </h1>
      <dl className="mt-6 space-y-3 text-sm">
        <div>
          <dt className="text-muted-foreground">Requesting app</dt>
          <dd className="font-semibold wrap-anywhere">
            <bdi>{clientName || "Unnamed app"}</bdi>
          </dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Your Wiki account</dt>
          <dd className="wrap-anywhere">
            <bdi>{accountEmail}</bdi>
          </dd>
        </div>
      </dl>
      <p className="text-muted-foreground mt-3 text-sm">
        The app supplies its name. Only continue if you started this connection
        and trust the app.
      </p>
      <div className="my-6 border-y py-6">
        <h2 className="font-semibold">Read documents you can access</h2>
        <p className="text-muted-foreground mt-2 text-sm">
          Find and read your accessible Wiki documents and existing short links.
          This does not give the app access to documents you cannot open.
        </p>
        {requestsTransform ? (
          <OptionalPermission
            checked={transformApproved}
            description="The app can request polishing and reorganization, including editing original documents in place."
            disabled={disabled}
            label="Also allow document changes"
            onChange={setTransformApproved}
          />
        ) : null}
        {requestsPublish ? (
          <OptionalPermission
            checked={publishApproved}
            description="The app can publish artifacts (web pages) to your My Drive, choose who at Sarj can open them, and update or delete the artifacts you published. It cannot make them public."
            disabled={disabled}
            label="Also allow publishing artifacts"
            onChange={setPublishApproved}
          />
        ) : null}
        {requestsTransform || requestsPublish ? (
          <p className="text-muted-foreground mt-6 text-sm">
            Leave everything unchecked for read-only access.
          </p>
        ) : null}
      </div>
      <div className="flex flex-wrap justify-end gap-3">
        <Button
          disabled={disabled}
          onClick={() => void decide("deny")}
          variant="outline"
        >
          Deny
        </Button>
        <Button
          disabled={disabled}
          onClick={async () => {
            await decide(approval);
          }}
        >
          {APPROVAL_LABELS[approval]}
        </Button>
      </div>
      <p
        className="text-muted-foreground mt-4 text-sm"
        role={status === "unknown" ? "alert" : "status"}
      >
        {STATUS_COPY[status]}
      </p>
      {(status === "unknown" || status === "checking") && (
        <Button
          className="mt-3"
          disabled={status === "checking"}
          onClick={() => void recover()}
          variant="outline"
        >
          Check status
        </Button>
      )}
    </section>
  );
}

function approvalCommand({
  publish,
  transform,
}: Readonly<{ publish: boolean; transform: boolean }>): ApprovalCommand {
  if (transform && publish) return "approve_transform_and_publish";
  if (transform) return "approve_transform";
  if (publish) return "approve_publish";
  return "approve_read";
}

function OptionalPermission({
  checked,
  description,
  disabled,
  label,
  onChange,
}: Readonly<{
  checked: boolean;
  description: string;
  disabled: boolean;
  label: string;
  onChange: (checked: boolean) => void;
}>) {
  const id = useId();
  const descriptionId = useId();
  return (
    <div className="mt-6 flex items-start gap-3">
      <Checkbox
        aria-describedby={descriptionId}
        checked={checked}
        className="mt-1"
        disabled={disabled}
        id={id}
        onCheckedChange={(next) => onChange(next === true)}
      />
      <div>
        <label className="font-semibold" htmlFor={id}>
          {label}
        </label>
        <p className="text-muted-foreground mt-2 text-sm" id={descriptionId}>
          {description}
        </p>
      </div>
    </div>
  );
}
