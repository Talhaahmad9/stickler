import { describe, expect, test } from "vitest";
import { parseSetting } from "./env-schema";

function errorFor(value: string | undefined) {
  try {
    parseSetting({ DATABASE_URL: value }, "DATABASE_URL");
  } catch (error) {
    return String(error);
  }
  throw new Error("expected parseSetting to reject the value");
}

describe("parseSetting", () => {
  test("accepts a Postgres URL", () => {
    const url = "postgresql://user:pw@example.test/db";
    expect(parseSetting({ DATABASE_URL: url }, "DATABASE_URL")).toBe(url);
  });

  test("reads AI_URL without needing DATABASE_URL", () => {
    const url = "http://127.0.0.1:8000";
    expect(parseSetting({ AI_URL: url }, "AI_URL")).toBe(url);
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
