/**
 * Lightweight in-memory GET JSON cache with TTL and in-flight request deduplication.
 * Designed for semi-static endpoints (e.g., /api/jobs/taxonomy, /api/jobs/count).
 */
interface CacheEntry<T> {
  expiresAt: number;
  data: T;
}

const responseCache = new Map<string, CacheEntry<unknown>>();
const inFlightRequests = new Map<string, Promise<unknown>>();

export async function fetchJsonCached<T>(
  url: string,
  options?: { ttlMs?: number; init?: RequestInit }
): Promise<T> {
  const ttlMs = options?.ttlMs ?? 60_000;
  const now = Date.now();

  const cached = responseCache.get(url);
  if (cached && cached.expiresAt > now) {
    return cached.data as T;
  }

  const inFlight = inFlightRequests.get(url);
  if (inFlight) {
    return inFlight as Promise<T>;
  }

  const promise = (async () => {
    try {
      const res = await fetch(url, options?.init);
      if (!res.ok) {
        throw new Error(`Request failed (${res.status}) for ${url}`);
      }
      const data = (await res.json()) as T;
      responseCache.set(url, { data, expiresAt: Date.now() + ttlMs });
      return data;
    } finally {
      inFlightRequests.delete(url);
    }
  })();

  inFlightRequests.set(url, promise);
  return promise;
}

export function clearApiCache(prefix?: string): void {
  if (!prefix) {
    responseCache.clear();
    return;
  }
  for (const key of responseCache.keys()) {
    if (key.startsWith(prefix)) {
      responseCache.delete(key);
    }
  }
}
