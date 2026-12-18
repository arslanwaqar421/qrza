/**
 * A request body as text, or null when it is over `limit` bytes. Reads the
 * stream with a byte counter, so a body without (or lying about) its
 * Content-Length is never held in memory past the limit.
 */
export async function readBodyText(
  request: Pick<Request, "headers" | "body">,
  limit: number,
): Promise<string | null> {
  const declared = request.headers.get("content-length");
  if (declared !== null && Number(declared) > limit) return null;
  if (!request.body) return "";
  const reader = request.body.getReader();
  const decoder = new TextDecoder();
  let total = 0;
  let text = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > limit) {
      await reader.cancel();
      return null;
    }
    text += decoder.decode(value, { stream: true });
  }
  return text + decoder.decode();
}
