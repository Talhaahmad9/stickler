import "server-only";
import { parseEnv } from "./env-schema";

// A function, so that building a page without settings does not fail.
export function getEnv() {
  return parseEnv(process.env);
}
