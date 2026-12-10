// Photos and videos on their way out: uploading as soon as they are picked, removable until sent.
import { useRef, useState } from "react";
import { MAX_BYTES, MAX_FILES, startUpload, type Progress, type Upload } from "./uploads.ts";

export type Media = { id: string; size: number; name: string; private?: true };
export type Item = {
  file: File;
  preview: string;
  upload: Upload;
  progress: Progress;
  private: boolean; // deleted once it's been used
};

export type Attachments = {
  items: Item[];
  problem: string;
  add(files: File[]): void;
  remove(id: string): void;
  lock(id: string): void;
  clear(): void;
  /** Waits for every upload; null when one failed. */
  ready(): Promise<Media[] | null>;
};

function toMedia(i: Item): Media {
  const media: Media = { id: i.upload.id, size: i.file.size, name: i.file.name };
  if (i.private) media.private = true;
  return media;
}

export function useAttachments(secret: string): Attachments {
  const [items, setItems] = useState<Item[]>([]);
  const [problem, setProblem] = useState("");
  const now = useRef<Item[]>([]); // what's attached right now, for the callbacks that outlive a render

  function change(next: Item[]) {
    now.current = next;
    setItems(next);
  }

  function add(files: File[]) {
    setProblem("");
    const total = [...now.current.map((i) => i.file), ...files].reduce((n, f) => n + f.size, 0);
    if (total > MAX_BYTES) return setProblem("That's over 1 GB together. Send fewer at once.");
    if (now.current.length + files.length > MAX_FILES)
      return setProblem(`That's over ${MAX_FILES} files. Send fewer at once.`);
    change([
      ...now.current,
      ...files.map((file) => {
        const upload = startUpload(secret, file, (progress) =>
          change(now.current.map((i) => (i.upload.id === upload.id ? { ...i, progress } : i))),
        );
        return {
          file,
          upload,
          preview: URL.createObjectURL(file),
          private: false,
          progress: { have: 0, state: "queued" as const, error: "" },
        };
      }),
    ]);
  }

  function remove(id: string) {
    for (const i of now.current)
      if (i.upload.id === id) {
        i.upload.cancel();
        URL.revokeObjectURL(i.preview);
      }
    setProblem("");
    change(now.current.filter((i) => i.upload.id !== id));
  }

  /** Private, or not. Uploads wait in the same place either way, so this can change until it's sent. */
  function lock(id: string) {
    change(now.current.map((i) => (i.upload.id === id ? { ...i, private: !i.private } : i)));
  }

  function clear() {
    for (const i of now.current) URL.revokeObjectURL(i.preview);
    change([]);
  }

  async function ready(): Promise<Media[] | null> {
    for (;;) {
      const before = now.current.map((i) => i.upload);
      await Promise.all(before.map((u) => u.finished));
      if (now.current.some((i) => !before.includes(i.upload))) continue; // one was added meanwhile
      const ok = await Promise.all(now.current.map((i) => i.upload.finished));
      if (ok.includes(false)) return null;
      return now.current.map(toMedia);
    }
  }

  return { items, problem, add, remove, lock, clear, ready };
}
