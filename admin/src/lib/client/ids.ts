const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** True when ``value`` is a UUID, so an id from the address can go into an API path. */
export function isUuid(value: string): boolean {
  return UUID.test(value);
}

/**
 * A fresh Idempotency-Key: 16 random bytes as 32 lowercase hex characters.
 * Uses getRandomValues, which unlike randomUUID also works over plain HTTP.
 */
export function newIdempotencyKey(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}
