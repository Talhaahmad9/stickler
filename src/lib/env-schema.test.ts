import { describe, expect, test } from "vitest";
import { parseEnv } from "./env-schema";

function errorFor(value: string | undefined) {
  try {
    parseEnv({ DATABASE_URL: value });
  } catch (error) {
    return String(error);
  }
  throw new Error("expected parseEnv to reject the value");
}

describe("parseEnv", () => {
  test("accepts a Postgres URL", () => {
    const url = "postgresql://user:pw@example.test/db";
    expect(parseEnv({ DATABASE_URL: url }).DATABASE_URL).toBe(url);
  });

  test("rejects a missing DATABASE_URL", () => {
    expect(errorFor(undefined)).toContain("DATABASE_URL");
  });

  test.each(["", "s3cret-value", "https://user:s3cret-value@example.test/db"])(
    "rejects %j without showing it",
    (value) => {
      const message = errorFor(value);
      expect(message).toContain("DATABASE_URL");
      expect(message).not.toContain("s3cret-value");
    },
  );
});
