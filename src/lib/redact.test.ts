import { expect, test } from "vitest";
import { redactUrl } from "./redact";

test("hides the connection string and the password on their own", () => {
  const url = "postgresql://user:p%40ss@example.test/db";
  const text = `bad URL ${url}, password p%40ss or p@ss`;

  expect(redactUrl(text, url)).toBe(
    "bad URL [hidden], password [hidden] or [hidden]",
  );
});
