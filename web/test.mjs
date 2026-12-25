import { chromium } from "playwright-core";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
const { KG_HOME, KG_HOST, KG_PORT, KG_DB_PORT } = process.env;
assert(
  KG_HOST === "127.0.0.1" && KG_DB_PORT && KG_DB_PORT !== "16379" && KG_HOME,
);
const url = `http://127.0.0.1:${KG_PORT}`;
const token = (role) => readFileSync(`${KG_HOME}/${role}`, "utf8").trim();
async function rpc(
  method,
  args = {},
  role = "writer",
  origin = url,
  status = 200,
) {
  const res = await fetch(url + "/api/" + method, {
    method: "POST",
    headers: {
      Authorization: "Bearer " + token(role),
      Origin: origin,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ space: "gamestudio", ...args }),
  });
  assert.equal(res.status, status, method);
  if (status === 200) return res.json();
}
await rpc("browse", {}, "reader", "https://untrusted.invalid", 403);
await rpc("browse", { space: "personal" }, "reader", url, 403);
await rpc("write", {}, "reader", url, 403);
const first = (await rpc("browse")).result[0];
const p1 = await rpc("neighbors", { id: first.id, offset: 0, limit: 20 }),
  p2 = await rpc("neighbors", { id: first.id, offset: 20, limit: 20 });
assert(p1.more && !p2.more);
assert.equal(new Set([...p1.nodes, ...p2.nodes].map((x) => x.id)).size, 23);
assert.equal(p1.center.id, first.id);
assert.equal(p1.links_more, false);
await rpc("entity", { space: "personal", name: "PX45" }, "reader", url, 403);
await rpc("neighbors", { space: "personal", id: first.id }, "reader", url, 403);
const members = await rpc("entity", { name: "PX45" }, "reader");
assert(members.more && members.claims.length === 20);
const b = await chromium.launch({
  executablePath: process.env.CHROME || "/usr/bin/google-chrome",
});
const errors = [];
async function session(role = "writer") {
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } });
  p.setDefaultTimeout(5000);
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("dialog", (d) => d.accept());
  await p.goto(url);
  await p.fill("#token", token(role));
  await p.click("button[type=submit]");
  await p.waitForSelector(".result");
  return p;
}
try {
  const a = await session(),
    c = await session();
  const btn = (p, id) => p.getByTestId(id).click();
  const input = (p, k) => p.locator(`[name=${k}]`);
  await a.click("#new");
  const fields = {
    subject: "Example",
    relation: "supports",
    target: "PX45",
    fact: "편집 전",
    source: "test",
  };
  for (const [k, v] of Object.entries(fields)) await input(a, k).fill(v);
  await btn(a, "save");
  await a.waitForSelector("[data-testid=delete]");
  await a.waitForSelector("canvas");
  const status = (p, text) =>
    p.waitForFunction(
      (t) => document.querySelector("[data-testid=graph-status]")?.textContent?.startsWith(t),
      text,
    );
  // New record becomes the root: itself, entity PX45 and the first 20 of 24 sharers.
  await status(a, "노드 22/300 · 펼침 1");
  await btn(a, "graph-more");
  await status(a, "노드 26/300 · 펼침 1");
  assert(await a.getByTestId("graph-collapse").isDisabled());
  await c.locator(".result").filter({ hasText: "Example" }).first().click();
  await input(c, "fact").fill("다른 초안");
  await input(a, "fact").fill("새 본문");
  await btn(a, "save");
  await c.waitForSelector("[data-conflict]", { state: "attached" });
  assert.equal(await input(c, "fact").inputValue(), "다른 초안");
  const { id } = (await rpc("search", { query: "Example" })).result.find(
    (x) => x.subject === "Example",
  );
  await rpc("update", { id, revision: 1, fact: "stale" }, "writer", url, 409);
  assert.equal((await rpc("read", { id })).fact, "새 본문");
  await a.getByTestId("link-target").fill(first.id);
  await a.getByTestId("link-relation").fill("Supports");
  await btn(a, "link-add");
  await btn(a, "unlink");
  await a.getByTestId("unlink").waitFor({ state: "detached" });
  await btn(a, "delete");
  await a.getByTestId("delete").waitFor({ state: "detached" });
  await btn(a, "history");
  await btn(a, "restore-1");
  await a.waitForFunction(
    () => document.querySelector("[name=fact]")?.value === "편집 전",
  );
  const history = await rpc("history", { id });
  assert.deepEqual(
    history.map((x) => x.operation),
    ["restore", "delete", "update", "write"],
  );
  assert.equal(history[0].actor.principal, "writer");
  assert.equal((await rpc("neighbors", { id })).links.length, 0);
  const r = await session("reader");
  assert(await r.locator("#new").isDisabled());
  await r.fill("#query", "Example");
  await r.press("#query", "Enter");
  await r.locator(".result").filter({ hasText: "Example" }).first().click();
  await r.waitForSelector("canvas");
  assert.deepEqual(errors, []);
  console.log(
    "PASS origin, grants, paging, graph, live updates, conflict, draft, links, history, delete, restore, search",
  );
} finally {
  await b.close();
}
