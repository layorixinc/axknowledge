// WO-30: run the 'ax' MCP Authorization header the way OMP does: a value starting with "!" is a
// command for OMP's built-in brush shell (@oh-my-pi/pi-natives executeShell), on every OS.
// Runs under Bun like OMP (the package uses import.meta.dir).
// Usage: PI_NATIVES_DIR=<node_modules/@oh-my-pi/pi-natives> bun client/check-header.mjs <mcp.json> <expected value>
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import assert from "node:assert/strict";

const [config, expected] = process.argv.slice(2);
// PI_NATIVES_DIR: the installed @oh-my-pi/pi-natives folder (an ESM-only package).
const { executeShell } = await import(pathToFileURL(join(process.env.PI_NATIVES_DIR, "native/index.js")).href);
const header = JSON.parse(readFileSync(config, "utf8")).mcpServers.ax.headers.Authorization;
assert.ok(header.startsWith("!"), "the header is a command");
let output = "";
const result = await executeShell({ command: header.slice(1), timeoutMs: 10_000 }, (err, chunk) => {
  if (!err) output += chunk;
});
assert.equal(result.exitCode, 0, `exit ${result.exitCode}: ${output}`);
// OMP trims stdout before using it.
assert.equal(output.trim(), expected);
console.log(`PASS header command on ${process.platform}`);
