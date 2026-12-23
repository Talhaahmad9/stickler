import { neon } from "@neondatabase/serverless";
import { parseSetting } from "../src/lib/env-schema.ts";
import { redactUrl } from "../src/lib/redact.ts";

function fail(reason: string) {
  console.error(`Database check failed. ${reason}`);
  process.exitCode = 1;
}

async function checkDatabase(url: string) {
  try {
    await neon(url)`select 1`;
    console.log("Database check passed.");
  } catch (error) {
    // The driver can quote the connection string in its errors.
    const message = error instanceof Error ? error.message : String(error);
    fail(redactUrl(message, url));
  }
}

try {
  await checkDatabase(parseSetting(process.env, "DATABASE_URL"));
} catch (error) {
  fail(`${(error as Error).message}. Set it in .env.local.`);
}
