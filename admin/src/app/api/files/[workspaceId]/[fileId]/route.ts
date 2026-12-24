import type { NextRequest } from "next/server";

import { handleDownload } from "@/lib/server/files";

type Context = { params: Promise<{ workspaceId: string; fileId: string }> };

export async function GET(request: NextRequest, context: Context) {
  const { workspaceId, fileId } = await context.params;
  return handleDownload(request, workspaceId, fileId);
}
