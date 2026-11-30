import { execFile, spawn } from 'node:child_process';
import { copyFile, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { promisify } from 'node:util';
import { expect, test } from '@playwright/test';

const run = promisify(execFile);

test('runs the standalone Windows app and keeps encrypted printer settings after restart', async ({ page, request }) => {
  const sandbox = await mkdtemp(join(tmpdir(), 'Printer Watcher % test '));
  const dataDir = join(sandbox, 'Printer Watcher');
  const keyPath = join(dataDir, 'encryption.key');
  const exe = join(sandbox, 'PrinterWatcher.exe');
  const windows = process.env.SystemRoot ?? 'C:\\Windows';
  let stopApp: (() => Promise<void>) | undefined;

  async function startApp() {
    const child = spawn(exe, ['--no-browser'], {
      cwd: sandbox,
      env: {
        SystemRoot: windows,
        PATH: join(windows, 'System32'),
        LOCALAPPDATA: sandbox,
        TEMP: sandbox,
        TMP: sandbox,
      },
      windowsHide: true,
    });
    const closed = new Promise<void>(done => child.once('close', () => done()));
    stopApp = async () => {
      if (child.pid && child.exitCode === null) {
        await run(join(windows, 'System32', 'taskkill.exe'), ['/pid', String(child.pid), '/T', '/F']);
      }
      await closed;
    };
    const logs: string[] = [];
    child.on('error', error => logs.push(error.message));
    child.stdout.on('data', chunk => logs.push(String(chunk)));
    child.stderr.on('data', chunk => logs.push(String(chunk)));
    try {
      await expect.poll(async () => {
        // Require Uvicorn startup from this process before checking the port.
        if (!logs.join('').includes('Application startup complete.')) return false;
        const response = await request.get('/api/health/ready', { timeout: 1_000 }).catch(() => undefined);
        return response?.ok() ?? false;
      }, { timeout: 30_000 }).toBe(true);
    } catch (error) {
      throw new Error(logs.join(''), { cause: error });
    }
  }

  try {
    await copyFile(resolve('../dist/PrinterWatcher.exe'), exe);
    await writeFile(join(sandbox, '.env'), 'APP_ENCRYPTION_KEY=invalid-launch-directory-key\n');
    await mkdir(dataDir);
    await writeFile(join(dataDir, '.env'), 'ALLOWED_NETWORKS=192.0.2.0/24\n');
    await startApp();
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Printer Watcher' })).toBeVisible();
    const chime = await request.get((await page.locator('audio').getAttribute('src'))!);
    expect(chime.ok()).toBeTruthy();
    expect(chime.headers()['content-type']).toMatch(/^audio\//);
    expect((await request.get('/', { headers: { Host: 'other.example' } })).status()).toBe(400);

    await page.getByRole('button', { name: 'Add printer', exact: true }).click();
    await page.getByLabel('Display name').fill('Windows startup printer');
    await page.getByLabel('Printer IP address').fill('192.0.2.1');
    await page.getByLabel('SNMP community').fill('windows-test-secret');
    await page.getByLabel('Collection mode').selectOption('snmp_only');
    const created = page.waitForResponse(response => response.url().endsWith('/api/printers') && response.request().method() === 'POST');
    await page.getByRole('dialog').getByRole('button', { name: 'Add printer', exact: true }).click();
    const response = await created;
    expect(response.status()).toBe(201);
    const { id } = await response.json();
    const row = page.getByRole('row', { name: /Windows startup printer/ }).first();
    await expect(row).toBeVisible();
    const key = await readFile(keyPath);

    async function printerDetails() {
      const detail = await request.get(`/api/printers/${id}`);
      expect(detail.ok()).toBeTruthy();
      const body = await detail.text();
      expect(body).not.toContain('windows-test-secret');
      return JSON.parse(body).printer;
    }
    await expect.poll(async () => (await printerDetails()).last_poll_at, { timeout: 15_000 }).toBeTruthy();
    const previousPoll = (await printerDetails()).last_poll_at;

    await stopApp!();
    stopApp = undefined;
    await startApp();
    await page.reload();
    await expect(row).toBeVisible();
    expect(await readFile(keyPath)).toEqual(key);
    const refreshed = await request.post(`/api/printers/${id}/refresh`);
    expect(refreshed.status()).toBe(202);
    await expect.poll(async () => {
      const printer = await printerDetails();
      return printer.last_poll_at > previousPoll ? printer.current_observation.last_error : '';
    }, { timeout: 15_000 }).toMatch(/SNMP collection failed: (No SNMP response|.*unreachable|.*timed out)/i);
  } finally {
    await stopApp?.();
    await rm(sandbox, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
});
