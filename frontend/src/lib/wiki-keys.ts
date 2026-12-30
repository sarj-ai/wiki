const FOLDER_FILES_PREFIX = ["wiki", "folder-files"] as const;
const DRIVE_TREE_PREFIX = ["wiki", "drive-tree"] as const;
const DRIVE_SEARCH_PREFIX = ["wiki", "drive-search"] as const;

export const wikiKeys = {
  all: ["wiki"] as const,
  docIcons: ["wiki", "doc-icons"] as const,
  drives: ["wiki", "drives"] as const,
  driveSearch: (query: string) => [...DRIVE_SEARCH_PREFIX, query] as const,
  driveSearchSnippet: (fileId: string, query: string) =>
    [...DRIVE_SEARCH_PREFIX, "snippet", fileId, query] as const,
  driveTree: (driveId: string) => [...DRIVE_TREE_PREFIX, driveId] as const,
  driveTreePrefix: DRIVE_TREE_PREFIX,
  file: (fileId: string) => ["wiki", "file", fileId] as const,
  folderFiles: (folderId: string) =>
    [...FOLDER_FILES_PREFIX, folderId] as const,
  folderFilesPrefix: FOLDER_FILES_PREFIX,
  folderIcons: ["wiki", "folder-icons"] as const,
  page: (pageId: string) => ["wiki", "page", pageId] as const,
  pages: ["wiki", "pages"] as const,
  pageSharing: (pageId: string) => ["wiki", "page", pageId, "access"] as const,
  preferences: ["wiki", "preferences"] as const,
  skill: (name: string) => ["wiki", "skill", name] as const,
  skills: ["wiki", "skills"] as const,
  sortOrders: ["wiki", "sort-orders"] as const,
} as const;

export const authKeys = {
  me: ["auth", "me"] as const,
};
