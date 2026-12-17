"use client";

import { useEffect, useState } from "react";

import { API_URL } from "@/lib/config";

type Status = "checking" | "ok" | "unreachable";

export function ApiStatus() {
  const [status, setStatus] = useState<Status>("checking");

  useEffect(() => {
    const controller = new AbortController();
    fetch(`${API_URL}/health`, { signal: controller.signal })
      .then((response) => setStatus(response.ok ? "ok" : "unreachable"))
      .catch(() => {
        if (!controller.signal.aborted) setStatus("unreachable");
      });
    return () => controller.abort();
  }, []);

  const label = {
    checking: "Checking the API…",
    ok: "API is up",
    unreachable: `Can't reach the API at ${API_URL}`,
  }[status];

  return (
    <p className={status === "ok" ? "ok" : status === "unreachable" ? "fail" : "muted"}>
      {label}
    </p>
  );
}
