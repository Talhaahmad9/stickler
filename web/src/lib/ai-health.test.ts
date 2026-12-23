import { afterEach, expect, test, vi } from "vitest";
import { checkAi } from "./ai-health";

afterEach(() => {
  vi.unstubAllGlobals();
});

function stubReply(reply: Response) {
  const fetch = vi.fn().mockResolvedValue(reply);
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

test.each(["http://ai.test/base", "http://ai.test/base/"])(
  "calls /health under %s",
  async (baseUrl) => {
    const fetch = stubReply(Response.json({ status: "ok" }));

    await checkAi(baseUrl);

    expect(fetch.mock.calls[0]?.[0]).toBe("http://ai.test/base/health");
  },
);

test.each([
  ["an error status", Response.json({ status: "ok" }, { status: 500 })],
  ["another shape", Response.json({ status: "no" })],
  ["something that is not JSON", new Response("<html>")],
])("rejects %s", async (_, reply) => {
  stubReply(reply);

  await expect(checkAi("http://ai.test")).rejects.toThrow();
});
