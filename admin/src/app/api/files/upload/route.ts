import type { NextRequest } from "next/server";

import { handleUpload } from "@/lib/server/files";

export function POST(request: NextRequest) {
  return handleUpload(request);
}
