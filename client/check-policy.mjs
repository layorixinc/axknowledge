// The OMP policy extension starts the installed launcher on every OS (CI: .github/workflows/client.yml).
// A fake launcher in a HOME whose path has a space answers `axk scope`; the extension must pass it on.
import assert from "node:assert/strict";
import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const home = mkdtempSync(join(tmpdir(), "axk policy "));
process.env.HOME = process.env.USERPROFILE = home;
const bin = join(home, ".local", "bin");
mkdirSync(bin, { recursive: true });
const scope = JSON.stringify({ primary: "project:x", spaces: ["project:x", "gamestudio"] });
if (process.platform === "win32") {
  writeFileSync(join(bin, "axk.cmd"), `@echo off\r\nif "%1"=="scope" echo ${scope}\r\n`);
} else {
  writeFileSync(join(bin, "axk"), `#!/bin/sh\n[ "$1" = scope ] && echo '${scope}'\n`);
  chmodSync(join(bin, "axk"), 0o755);
}
let handler;
const { default: policy } = await import(pathToFileURL(process.argv[2]).href);
policy({ on: (event, fn) => { assert.equal(event, "before_agent_start"); handler = fn; } });
const out = await handler({}, { cwd: home });
assert.match(out.message.content, /Knowledge scope: project:x, gamestudio\./);
rmSync(join(bin), { recursive: true });
assert.equal(await handler({}, { cwd: home }), undefined); // no launcher: no scope, no substitute
rmSync(home, { recursive: true, force: true });
console.log("PASS policy extension on", process.platform);
