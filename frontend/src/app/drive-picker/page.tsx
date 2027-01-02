import type { Metadata } from "next";

import { DrivePickerWindow } from "@/components/drive-picker-window";

export const metadata: Metadata = { title: "Google Drive access" };

export default function DrivePickerPage() {
  return <DrivePickerWindow />;
}
