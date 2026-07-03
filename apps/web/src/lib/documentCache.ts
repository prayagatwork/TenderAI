export type TenderDocumentCacheRecord = {
  id: string;
  tenderId: number;
  documentIndex: number;
  name: string;
  sourceUrl: string;
  mimeType: string;
  cachedAt: string;
  blob: Blob;
};

const DB_NAME = "tenderai-document-cache";
const STORE_NAME = "documents";
const DB_VERSION = 1;

export function tenderDocumentCacheKey(tenderId: number, documentIndex: number) {
  return `${tenderId}:${documentIndex}`;
}

function requestToPromise<T>(request: IDBRequest<T>) {
  return new Promise<T>((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("IndexedDB request failed"));
  });
}

function openDocumentDb() {
  return new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, DB_VERSION);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME, { keyPath: "id" });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("Unable to open document cache"));
  });
}

export async function putTenderDocument(record: TenderDocumentCacheRecord) {
  const db = await openDocumentDb();
  try {
    const tx = db.transaction(STORE_NAME, "readwrite");
    const store = tx.objectStore(STORE_NAME);
    await requestToPromise(store.put(record));
  } finally {
    db.close();
  }
}

export async function getTenderDocument(tenderId: number, documentIndex: number) {
  const db = await openDocumentDb();
  try {
    const tx = db.transaction(STORE_NAME, "readonly");
    const store = tx.objectStore(STORE_NAME);
    return (await requestToPromise(store.get(tenderDocumentCacheKey(tenderId, documentIndex)))) as TenderDocumentCacheRecord | undefined;
  } finally {
    db.close();
  }
}

export async function listCachedTenderDocumentIndexes(tenderId: number, documentIndexes: number[]) {
  const found: number[] = [];
  await Promise.all(
    documentIndexes.map(async (documentIndex) => {
      const record = await getTenderDocument(tenderId, documentIndex);
      if (record) found.push(documentIndex);
    })
  );
  return found;
}

export function openCachedTenderDocument(record: TenderDocumentCacheRecord) {
  const url = URL.createObjectURL(record.blob);
  window.open(url, "_blank", "noopener,noreferrer");
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
