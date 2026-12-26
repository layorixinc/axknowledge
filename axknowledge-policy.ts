import { execFile } from 'node:child_process';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { promisify } from 'node:util';

const run = promisify(execFile);

export default function knowledgePolicy(pi: any) {
  pi.on('before_agent_start', async (event: { reason?: string }, ctx: { cwd: string }) => {
    if (event.reason === 'revive') return;
    let scope;
    try {
      // Windows runs the installer's axk.cmd launcher, which needs a shell; quote the path for spaces.
      const windows = process.platform === 'win32';
      const launcher = join(homedir(), '.local', 'bin', windows ? 'axk.cmd' : 'axk');
      const axk = windows ? `"${launcher}"` : launcher;
      const options = { cwd: ctx.cwd, timeout: windows ? 4000 : 2000, shell: windows };
      const { stdout } = await run(axk, ['scope'], options).catch(async () => {
        const retry = await run(axk, ['sync', '--current'], {
          ...options, timeout: windows ? 6000 : 4000, env: { ...process.env, KG_TIMEOUT: '2' },
        });
        if (!JSON.parse(retry.stdout).synced.length) throw new Error('No pending registration');
        return run(axk, ['scope'], options);
      });
      scope = JSON.parse(stdout);
    } catch {
      // No registered scope: never substitute a shared space.
      return;
    }
    if (!scope.spaces.every((s: string) => /^[a-z][a-z0-9_-]*(?::[a-z0-9_-]+)?$/.test(s))) return;
    return { message: {
      customType: 'axknowledge-policy', display: false,
      content: `Knowledge scope: ${scope.spaces.join(', ')}. Before substantive project work use skill://axknowledge and axk recall with a short, non-sensitive topic. Record verified evidence in ${scope.primary} without a separate approval. Only reusable non-private development facts may also go to development if in scope. Require explicit user confirmation before changing a conflicting decision or deleting knowledge. Credentials and grants are administrator-only. Never send raw prompts, secrets or logs; respect user restrictions.`,
    } };
  });
}
