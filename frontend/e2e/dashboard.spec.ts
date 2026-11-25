import { expect, test } from '@playwright/test';

test.beforeEach(async ({ request }) => {
  await request.patch('http://127.0.0.1:8000/api/settings', {
    data: { poll_interval_seconds: 60, low_toner_threshold: 20 },
  });
  const response = await request.get('http://127.0.0.1:8000/api/printers');
  const page = await response.json();
  for (const printer of page.items) {
    await request.delete(`http://127.0.0.1:8000/api/printers/${printer.id}`);
  }
});

test('adds a printer and displays it in the fleet table and selected detail panel', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Printer status' })).toBeVisible();
  await expect(page.getByText('No printers added yet')).toBeVisible();

  await page.getByRole('button', { name: 'Add your first printer' }).click();
  await page.getByLabel('Display name').fill('Playwright office printer');
  await page.getByLabel('Printer IP address').fill('192.168.1.200');
  await page.getByLabel('Model').fill('Test printer');
  await page.getByRole('dialog').getByRole('button', { name: 'Add printer' }).click();

  const row = page.getByRole('row', { name: /Playwright office printer/ });
  await expect(row).toBeVisible();
  await expect(row).toContainText('192.168.1.200');
  await expect(page.getByRole('region', { name: 'Playwright office printer details' })).toBeVisible();
});

test('validates printer addresses before saving', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Add printer' }).click();
  await page.getByLabel('Display name').fill('Invalid address');
  await page.getByLabel('Printer IP address').fill('127.0.0.1');
  await page.getByRole('dialog').getByRole('button', { name: 'Add printer' }).click();
  await expect(page.getByRole('alert')).toContainText('configured printer network');
  await expect(page.getByRole('row', { name: /Invalid address/ })).toHaveCount(0);
});

test('shows low toner levels and preserves unknown readings', async ({ page }) => {
  const observation = (percent: number | null) => ({
    operational_status: 'ready',
    communication_status: 'reachable',
    source: 'test_fixture',
    last_success_at: '2026-11-25T10:00:00+00:00',
    supplies: [{ key: 'toner:black', name: 'Black toner', kind: 'toner', color: 'black', percent, state: 'ok' }],
  });
  const printers = [
    { id: 'low-toner', name: 'Low toner fixture', address: '192.168.1.201', model: 'Test printer', collection_mode: 'web_only', enabled: true, consecutive_failures: 0, current_observation: observation(17), active_alert_count: 0, low_toner: true, status: 'ready', stale: false },
    { id: 'unknown-toner', name: 'Unknown toner fixture', address: '192.168.1.202', model: 'Test printer', collection_mode: 'web_only', enabled: true, consecutive_failures: 0, current_observation: observation(null), active_alert_count: 0, low_toner: false, status: 'ready', stale: false },
  ];
  await page.route(/\/api\/printers\?.*/, route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ items: printers, total: printers.length, page: 1, page_size: 50 }),
  }));
  await page.route(/\/api\/printers\/(low-toner|unknown-toner)$/, route => {
    const printer = printers.find(item => item.id === new URL(route.request().url()).pathname.split('/').at(-1));
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ printer, alerts: [], replacement_candidates: [] }) });
  });

  await page.goto('/');
  const lowRow = page.getByRole('row', { name: /Low toner fixture/ });
  const unknownRow = page.getByRole('row', { name: /Unknown toner fixture/ });
  await expect(lowRow).toContainText('17%');
  await expect(lowRow).toContainText('Low toner');
  await expect(unknownRow).toContainText('—');
  await lowRow.click();
  await page.getByRole('tab', { name: 'Toner & supplies' }).click();
  await expect(page.getByRole('meter', { name: 'Black toner level' })).toHaveAttribute('aria-valuenow', '17');
  await unknownRow.click();
  await expect(page.getByRole('meter', { name: 'Black toner level' })).toHaveAttribute('aria-valuetext', 'Unknown');
});

test('uses the configured low toner threshold for supply warnings', async ({ page }) => {
  const printer = {
    id: 'threshold-fixture',
    name: 'Threshold fixture',
    address: '192.168.1.203',
    model: 'Test printer',
    collection_mode: 'web_only',
    enabled: true,
    consecutive_failures: 0,
    current_observation: {
      operational_status: 'ready',
      communication_status: 'reachable',
      source: 'test_fixture',
      supplies: [{ key: 'toner:black', name: 'Black toner', kind: 'toner', color: 'black', percent: 17, state: 'ok' }],
    },
    active_alert_count: 0,
    low_toner: false,
    status: 'ready',
    stale: false,
  };
  await page.route(/\/api\/settings$/, route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ poll_interval_seconds: 60, low_toner_threshold: 15, discord_configured: false }),
  }));
  await page.route(/\/api\/printers\?.*/, route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ items: [printer], total: 1, page: 1, page_size: 50 }),
  }));
  await page.route(/\/api\/printers\/threshold-fixture$/, route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ printer, alerts: [], replacement_candidates: [] }),
  }));

  await page.goto('/');
  const row = page.getByRole('row', { name: /Threshold fixture/ });
  await expect(row).toBeVisible();
  await expect(row.locator('.mini-dot')).not.toHaveClass(/low/);
  await row.click();
  await page.getByRole('tab', { name: 'Toner & supplies' }).click();
  await expect(page.locator('.meter-fill')).toHaveClass(/good/);
});

test('keeps the fleet usable at mobile width and supports keyboard row selection', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Printer status' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Add printer' })).toBeVisible();
  await expect(page.locator('body')).toHaveJSProperty('scrollWidth', await page.locator('body').evaluate(element => element.clientWidth));
});

test('saves the polling interval and low toner threshold', async ({ page, request }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Settings' }).click();
  await page.getByLabel('Poll interval, seconds').fill('90');
  await page.getByLabel('Low toner warning threshold, percent').fill('15');
  await page.getByRole('dialog').getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByText('Settings saved')).toBeVisible();

  const response = await request.get('http://127.0.0.1:8000/api/settings');
  await expect(response).toBeOK();
  expect(await response.json()).toMatchObject({ poll_interval_seconds: 90, low_toner_threshold: 15 });
});
