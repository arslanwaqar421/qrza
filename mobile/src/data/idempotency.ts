/**
 * Idempotency keys for writes that create something (a payment, an expense):
 * one per attempt, so a retry of the same write (after a timeout, say) is
 * applied once. A key only has to be unique for the person and workspace; it
 * is not a secret.
 */

/** The 64 characters the API allows in a key. */
const ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
/** Characters of a key; the API takes 16 to 128. */
export const KEY_LENGTH = 32;
/** Random characters a key without a secure random source still gets. */
const FALLBACK_RANDOM = 20;

type RandomSource = { getRandomValues?: unknown } | null | undefined;

let counter = 0;

/**
 * A new key of at least 32 characters from [A-Za-z0-9_-]: from the platform's
 * secure random source when there is one, otherwise from the time, a counter
 * and Math.random, which is unique enough for this.
 */
export function newIdempotencyKey(
  source: RandomSource = (globalThis as { crypto?: RandomSource }).crypto,
): string {
  if (source && typeof source.getRandomValues === "function") {
    const bytes = new Uint8Array(KEY_LENGTH);
    (source.getRandomValues as (array: Uint8Array) => Uint8Array).call(source, bytes);
    return Array.from(bytes, (byte) => ALPHABET[byte & 63]).join("");
  }
  // Expected on Hermes; a key only has to be unique per user and workspace, so this is enough.
  counter = (counter + 1) % Number.MAX_SAFE_INTEGER;
  let key = `${Date.now().toString(36)}_${counter.toString(36)}_`;
  for (let added = 0; added < FALLBACK_RANDOM || key.length < KEY_LENGTH; added += 1) {
    key += ALPHABET[Math.floor(Math.random() * ALPHABET.length) & 63];
  }
  return key;
}
