// Kept apart from env.ts so that tests and scripts can use it outside Next.js,
// where `server-only` does not resolve. It holds no values, only the rules.
import { z } from "zod";

const schema = z.object({
  DATABASE_URL: z.url({ protocol: /^postgres(ql)?$/, hostname: /.+/ }),
});

export function parseEnv(source: Record<string, string | undefined>) {
  const result = schema.safeParse(source);
  if (result.success) return result.data;

  // Only names go into the message: the values are secrets.
  const names = result.error.issues.map((issue) => issue.path.join("."));
  throw new Error(`Missing or badly formed setting: ${names.join(", ")}`);
}
