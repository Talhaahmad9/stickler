import { connection } from "next/server";
import { checkAi } from "@/lib/ai-health";
import { getSetting } from "@/lib/env";

export async function GET() {
  // Wait for a real request: AI_URL does not exist during a build.
  await connection();

  try {
    await checkAi(getSetting("AI_URL"));
    return Response.json({ web: "ok", ai: "ok" });
  } catch (error) {
    // The name only: a message could carry the private address.
    console.error("AI health check failed:", (error as Error).name);
    return Response.json({ web: "ok", ai: "unavailable" }, { status: 503 });
  }
}
