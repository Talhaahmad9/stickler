import "server-only";
import { parseSetting } from "./env-schema";

// Read on request, so that building a page without settings does not fail.
export function getSetting(name: Parameters<typeof parseSetting>[1]) {
  return parseSetting(process.env, name);
}
