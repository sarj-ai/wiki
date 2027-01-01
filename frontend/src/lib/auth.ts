import type { z } from "zod";

import { logoutAction } from "@/app/actions/wiki-actions";
import { runAction } from "@/lib/action-client";
import { API_URL } from "@/lib/env";
import type { userProfile } from "@/lib/wiki-schemas";

export type User = z.output<typeof userProfile>;

export function getLoginUrl(reconnect = false): string {
  return `${API_URL}/auth/login${reconnect ? "?reconnect=true" : ""}`;
}

export async function logout(disconnect = false): Promise<void> {
  try {
    await runAction(async () => logoutAction(disconnect));
  } catch {
    // Logout is best-effort because the local session is already invalid.
  }
}
