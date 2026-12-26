// The OMP policy extension starts the installed launcher on every OS (CI: .github/workflows/client.yml).
// 1. A fake launcher in a HOME whose path has a space answers `axk scope`; the extension passes it on.
// 2. With a second argument, the real single-file axk (WO-29) is installed as ~/.local/bin/axk[.exe]
//    and resolves a project mapping in projects.json.
import assert from "node:assert/strict";
import { chmodSync, copyFileSync, mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const home = realpathSync.native(mkdtempSync(join(tmpdir(), "axk policy ")));
process.env.HOME = process.env.USERPROFILE = home;
const bin = join(home, ".local", "bin");
const windows = process.platform === "win32";
mkdirSync(bin, { recursive: true });
const scope = JSON.stringify({ primary: "project:x", spaces: ["project:x", "gamestudio"] });
if (windows) {
  writeFileSync(join(bin, "axk.cmd"), `@echo off\r\nif "%1"=="scope" echo ${scope}\r\n`);
} else {
  writeFileSync(join(bin, "axk"), `#!/bin/sh\n[ "$1" = scope ] && echo '${scope}'\n`);
  chmodSync(join(bin, "axk"), 0o755);
}
let handler;
const { default: policy } = await import(pathToFileURL(process.argv[2]).href);
policy({ on: (event, fn) => { assert.equal(event, "before_agent_start"); handler = fn; } });
let out = await handler({}, { cwd: home });
assert.match(out.message.content, /Knowledge scope: project:x, gamestudio\./);

if (process.argv[3]) {
  rmSync(bin, { recursive: true });
  mkdirSync(bin, { recursive: true });
  const real = join(bin, windows ? "axk.exe" : "axk");
  copyFileSync(process.argv[3], real);
  chmodSync(real, 0o755);
  const project = join(home, "game");
  mkdirSync(join(project, ".git"), { recursive: true });
  const rules = join(home, ".local", "share", "axknowledge");
  mkdirSync(rules, { recursive: true });
  writeFileSync(join(rules, "projects.json"), JSON.stringify({ [realpathSync.native(project)]: ["project:game", "common"] }));
  out = await handler({}, { cwd: project });
  assert.match(out.message.content, /Knowledge scope: project:game, common\./);
  console.log("PASS policy extension with the single-file axk");
}

rmSync(bin, { recursive: true });
assert.equal(await handler({}, { cwd: home }), undefined); // no launcher: no scope, no substitute
rmSync(home, { recursive: true, force: true });
console.log("PASS policy extension on", process.platform);
