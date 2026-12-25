import { chromium } from "playwright-core";
import assert from "node:assert/strict";
const { KG_HOST, KG_PORT, KG_DB_PORT } = process.env;
assert(KG_HOST === "127.0.0.1" && KG_DB_PORT && KG_DB_PORT !== "16379");
const url = `http://127.0.0.1:${KG_PORT}`;
// KG-42: no credentials. Origin and Host are still checked.
async function rpc(method, args = {}, origin = url, status = 200) {
  const res = await fetch(url + "/api/" + method, {
    method: "POST",
    headers: { Origin: origin, "Content-Type": "application/json" },
    body: JSON.stringify({ space: "gamestudio", ...args }),
  });
  assert.equal(res.status, status, method);
  if (status === 200) return res.json();
}
await rpc("browse", {}, "https://untrusted.invalid", 403);
assert.deepEqual(
  (await rpc("spaces")).map((s) => s.name),
  ["gamestudio", "personal"],
);
const first = (await rpc("browse")).result[0];
const p1 = await rpc("neighbors", { id: first.id, offset: 0, limit: 20 }),
  p2 = await rpc("neighbors", { id: first.id, offset: 20, limit: 20 });
assert(p1.more && !p2.more);
assert.equal(new Set([...p1.nodes, ...p2.nodes].map((x) => x.id)).size, 23);
assert.equal(p1.center.id, first.id);
assert.equal(p1.links_more, false);
assert.deepEqual(await rpc("entity", { space: "personal", name: "PX45" }), {
  claims: [],
  nodes: [],
  more: false,
});
const members = await rpc("entity", { name: "PX45" });
assert(members.more && members.claims.length === 20);
const b = await chromium.launch({
  executablePath: process.env.CHROME || "/usr/bin/google-chrome",
});
const errors = [];
async function session() {
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } });
  p.setDefaultTimeout(5000);
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("dialog", (d) => d.accept());
  await p.goto(url);
  await p.waitForSelector(".result");
  assert.equal(await p.locator("#token").count(), 0);
  assert.equal(await p.locator(".open-access").textContent(), "인증 없음 · LAN 개방");
  return p;
}
try {
  const a = await session(),
    c = await session();
  const btn = (p, id) => p.getByTestId(id).click();
  // Pairs of drawn node boxes that overlap (KG-43).
  const overlaps = (p) =>
    p.evaluate(() => {
      const boxes = document.querySelector(".gp-canvas")._cyreg.cy.nodes().map((n) => n.boundingBox());
      let n = 0;
      for (let i = 0; i < boxes.length; i++)
        for (let j = i + 1; j < boxes.length; j++) {
          const a = boxes[i], b = boxes[j];
          if (a.x1 < b.x2 && b.x1 < a.x2 && a.y1 < b.y2 && b.y1 < a.y2) n++;
        }
      return n;
    });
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
  // KG-43: the first view and "자동 정리" leave no overlapping node boxes; tidying keeps every node.
  assert.equal(await overlaps(a), 0);
  await btn(a, "graph-relayout");
  assert.equal(await overlaps(a), 0);
  await status(a, "노드 26/300 · 펼침 1");
  await c.locator(".result").filter({ hasText: "Example" }).first().click();
  await input(c, "fact").fill("다른 초안");
  await input(a, "fact").fill("새 본문");
  await btn(a, "save");
  await c.waitForSelector("[data-conflict]", { state: "attached" });
  assert.equal(await input(c, "fact").inputValue(), "다른 초안");
  const { id } = (await rpc("search", { query: "Example" })).result.find(
    (x) => x.subject === "Example",
  );
  await rpc("update", { id, revision: 1, fact: "stale" }, url, 409);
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
  assert.equal(history[0].actor.ip, "127.0.0.1");
  assert(!("principal" in history[0].actor));
  assert.equal((await rpc("neighbors", { id })).links.length, 0);
  const r = await session();
  await r.fill("#query", "Example");
  await r.press("#query", "Enter");
  await r.waitForSelector("canvas");
  assert.equal(await overlaps(r), 0);
  await r.locator(".result").filter({ hasText: "Example" }).first().click();
  await r.waitForSelector("canvas");
  // WO-09: every search result starts its title line with the score pill, then matched words below.
  const head = r.locator(".result .result-head").first();
  assert.match(await head.locator(":scope > :first-child").innerText(), /^\d+\.\d\d$/);
  assert.equal(await head.locator(":scope > :first-child").getAttribute("data-testid"), "score");
  assert.match(await r.getByTestId("match").first().innerText(), /일치/);
  // Options: relation filter and past revisions (the record now reads "편집 전"; r2 said "새 본문").
  assert.equal((await rpc("search", { query: "Example", relation: "NoSuch" })).result.length, 0);
  const past = (await rpc("search", { query: "새 본문", revisions: "all" })).result.find(
    (x) => x.id === id && x.superseded,
  );
  assert.deepEqual([past.revision, past.current_revision], [2, 4]);
  await r.locator(".search-options summary").click();
  await r.getByLabel("이전 버전 포함").check();
  await r.fill("#query", "새 본문");
  await r.press("#query", "Enter");
  await r.locator(".result.past").filter({ hasText: "이전 r2 · 현재 r4" }).first().waitFor();
  assert.deepEqual(errors, []);
  console.log(
    "PASS origin, open access, paging, graph, live updates, conflict, draft, links, history, delete, restore, search, scores, search options",
  );
} finally {
  await b.close();
}
