import type { NextRequest } from "next/server";

import { handlePicture } from "@/lib/server/files";

type Context = { params: Promise<{ pictureId: string }> };

export async function GET(request: NextRequest, context: Context) {
  return handlePicture(request, (await context.params).pictureId);
}
