declare module "libarchive.js/main.js" {
  export interface CompressedFile {
    name: string;
    size: number;
    extract(): Promise<File>;
  }

  export interface ArchiveFileEntry {
    /** Parent directory, normally empty or ending in "/". */
    path: string;
    file: CompressedFile;
  }

  export interface ArchiveHandle {
    getFilesArray(): Promise<ArchiveFileEntry[]>;
  }

  export const Archive: {
    init(options: { workerUrl: string }): void;
    open(file: File): Promise<ArchiveHandle>;
  };
}

declare module "libarchive.js/dist/worker-bundle.js?url" {
  const url: string;
  export default url;
}
