// Kept apart from env.ts so that tests and scripts can use it outside Next.js,
// where `server-only` does not resolve. It holds no values, only the rules.
import { z } from "zod";

const settings = {
  DATABASE_URL: z.url({ protocol: /^postgres(ql)?$/, hostname: /.+/ }),
  AI_URL: z.url({ protocol: /^https?$/, hostname: /.+/ }),
};

// One setting at a time, so a route does not fail over one it never uses.
export function parseSetting(
  source: Record<string, string | undefined>,
  name: keyof typeof settings,
) {
  const result = settings[name].safeParse(source[name]);
  if (result.success) return result.data;

  // Only the name goes into the message: the values are secrets.
  throw new Error(`Missing or badly formed setting: ${name}`);
}
