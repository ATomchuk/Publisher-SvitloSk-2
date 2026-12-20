// Webhook auth tests for the comment moderator (REQ-TEL-016).
//
// Run: node --test moderation-worker/test/index.test.mjs
import assert from "node:assert/strict";
import test from "node:test";

import worker from "../src/index.js";

const URL = "https://worker.test/telegram";
const SECRET = "test-secret-value";
const HEADERS = {
  "content-type": "application/json",
  "x-telegram-bot-api-secret-token": SECRET,
};

function post(env, { headers = HEADERS, body = "{}", url = URL } = {}) {
  return worker.fetch(new Request(url, { method: "POST", headers, body }), env);
}

test("missing WEBHOOK_SECRET fails closed with 500", async () => {
  const response = await post({});
  assert.equal(response.status, 500);
  assert.match(await response.text(), /misconfigured/);
});

test("wrong secret is rejected with 401", async () => {
  const response = await post(
    { WEBHOOK_SECRET: SECRET },
    { headers: { "content-type": "application/json", "x-telegram-bot-api-secret-token": "wrong" } },
  );
  assert.equal(response.status, 401);
});

test("valid secret accepts a no-op update", async () => {
  const response = await post(
    { WEBHOOK_SECRET: SECRET, DISCUSSION_GROUP_ID: "-1001" },
    { body: JSON.stringify({ update_id: 1 }) },
  );
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { ok: true });
});

test("wrong path is 404 even with a valid secret", async () => {
  const response = await post({ WEBHOOK_SECRET: SECRET }, { url: "https://worker.test/other" });
  assert.equal(response.status, 404);
});
