import { z } from "zod";

const TIMEOUT_MS = 5000;
const reply = z.object({ status: z.literal("ok") });

// Returns only if the Python part answers /health as expected.
export async function checkAi(baseUrl: string) {
  const url = `${baseUrl.replace(/\/$/, "")}/health`;
  const response = await fetch(url, {
    cache: "no-store",
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  if (!response.ok) throw new Error(`/health answered ${response.status}`);

  reply.parse(await response.json());
}
