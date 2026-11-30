import { expect, test } from '@playwright/test';

test('serves the dashboard and stores a printer secret without manual setup', async ({ page, request }) => {
  const health = await request.get('/api/health/ready');
  expect(health.ok()).toBeTruthy();
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Printer Watcher' })).toBeVisible();
  const chime = await request.get((await page.locator('audio').getAttribute('src'))!);
  expect(chime.ok()).toBeTruthy();
  expect(chime.headers()['content-type']).toMatch(/^audio\//);

  if (!process.env.EXPECT_PERSISTED) {
    await page.getByRole('button', { name: 'Add printer', exact: true }).click();
    await page.getByLabel('Display name').fill('Compose startup printer');
    await page.getByLabel('Printer IP address').fill('192.168.254.254');
    await page.getByLabel('SNMP community').fill('compose-test-secret');
    await page.getByRole('dialog').getByRole('button', { name: 'Add printer', exact: true }).click();
  }

  await expect(page.getByRole('row', { name: /Compose startup printer/ }).first()).toBeVisible();
  const printers = await request.get('/api/printers');
  expect(await printers.text()).not.toContain('compose-test-secret');
});
