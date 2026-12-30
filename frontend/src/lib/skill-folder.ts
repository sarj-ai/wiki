import { z } from "zod";

import type { SkillProposal } from "@/lib/generated/types.gen";

const MAX_FILES = 50;
const MAX_BYTES = 600_000;
const MAIN_FILE = "SKILL.md";
const LEFT_OUT = /^(?:\..*|node_modules|.*\.(?:pem|key|p12))$/iu;
const NAME = /^[a-z0-9]+(?:-[a-z0-9]+)*$/u;
const HEADER = /^\uFEFF?---\r?\n([\s\S]*?)\r?\n---/u;

export interface PickedFile {
  file: File;
  path: string;
}

export interface SkillFolder {
  files: SkillProposal["files"];
  leftOut: number;
  name: string;
}

export type ReadFolder =
  | { folder: SkillFolder; ok: true }
  | { ok: false; problem: string };

const FileEntrySchema = z.custom<FileSystemFileEntry>(
  (entry) => z.object({ isFile: z.literal(true) }).safeParse(entry).success,
);
const FolderEntrySchema = z.custom<FileSystemDirectoryEntry>(
  (entry) =>
    z.object({ isDirectory: z.literal(true) }).safeParse(entry).success,
);

export function filesFromInput(list: FileList): PickedFile[] {
  return [...list].map((file) => ({ file, path: file.webkitRelativePath }));
}

export async function filesFromDrop(
  entry: FileSystemEntry | null,
): Promise<PickedFile[]> {
  return entry?.isDirectory === true ? await walk(entry) : [];
}

export async function readSkillFolder(
  picked: readonly PickedFile[],
): Promise<ReadFolder> {
  const root = picked[0]?.path.split("/")[0] ?? "";
  if (root === "") return no("Choose a folder, not a file.");
  const kept = picked.filter(
    ({ path }) =>
      !path
        .split("/")
        .slice(1)
        .some((part) => LEFT_OUT.test(part)),
  );
  if (kept.length > MAX_FILES)
    return no(`This folder has more than ${MAX_FILES} files.`);
  if (kept.reduce((sum, { file }) => sum + file.size, 0) > MAX_BYTES)
    return no("This folder is over 600 KB.");

  const main = kept.find(({ path }) => path === `${root}/${MAIN_FILE}`);
  if (main === undefined)
    return no("This folder has no SKILL.md. Choose the folder that holds it.");
  const header = HEADER.exec(await main.file.text())?.[1] ?? "";
  const name = headerValue(header, "name");
  if (!NAME.test(name) || name.length > 64)
    return no(
      "The name in SKILL.md needs lowercase letters, numbers and dashes, like my-skill.",
    );
  if (!/^description:/mu.test(header))
    return no("Add a description at the top of SKILL.md.");

  const files = await inTurn(kept, async ({ file, path }) => ({
    content: base64(new Uint8Array(await file.arrayBuffer())),
    path: path.slice(root.length + 1),
  }));
  return {
    folder: { files, leftOut: picked.length - kept.length, name },
    ok: true,
  };
}

async function walk(entry: FileSystemEntry): Promise<PickedFile[]> {
  const single = FileEntrySchema.safeParse(entry);
  if (single.success) {
    const file = await new Promise<File>((resolve, reject) => {
      single.data.file(resolve, reject);
    });
    return [{ file, path: entry.fullPath.slice(1) }];
  }
  if (LEFT_OUT.test(entry.name)) return [];
  const children = await childrenOf(FolderEntrySchema.parse(entry));
  const found = await inTurn(children, walk);
  return found.flat();
}

async function childrenOf(
  folder: FileSystemDirectoryEntry,
): Promise<FileSystemEntry[]> {
  const reader = folder.createReader();
  const nextBatch = async (): Promise<FileSystemEntry[]> => {
    const batch = await new Promise<FileSystemEntry[]>((resolve, reject) => {
      reader.readEntries(resolve, reject);
    });
    return batch.length === 0 ? [] : [...batch, ...(await nextBatch())];
  };
  return await nextBatch();
}

function headerValue(header: string, field: string): string {
  const line = header
    .split(/\r?\n/u)
    .find((candidate) => candidate.startsWith(`${field}:`));
  return (line ?? "")
    .slice(field.length + 1)
    .trim()
    .replaceAll(/^["']|["']$/gu, "");
}

function base64(bytes: Uint8Array): string {
  return btoa(Array.from(bytes, (byte) => String.fromCodePoint(byte)).join(""));
}

async function inTurn<T, U>(
  items: Iterable<T>,
  read: (item: T) => Promise<U>,
): Promise<U[]> {
  const found: U[] = [];
  for await (const value of started(items, read)) found.push(value);
  return found;
}

async function* started<T, U>(
  items: Iterable<T>,
  read: (item: T) => Promise<U>,
): AsyncGenerator<U> {
  for (const item of items) yield read(item);
}

function no(problem: string): ReadFolder {
  return { ok: false, problem };
}
