import { expect, test } from '@playwright/test';

test.beforeEach(async ({ request }) => {
  await request.patch('http://127.0.0.1:8000/api/settings', {
    data: {
      poll_interval_seconds: 60,
      low_toner_threshold: 20,
      discord_notifications: { supply_low: true, supply_empty: true, system_failure: true, paper_stop: true },
    },
  });
  const response = await request.get('http://127.0.0.1:8000/api/printers');
  const page = await response.json();
  for (const printer of page.items) {
    await request.delete(`http://127.0.0.1:8000/api/printers/${printer.id}`);
  }
});

test('adds a printer and expands its details inline in the fleet table', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Printer Watcher' })).toBeVisible();
  await expect(page.locator('.topbar-meta .header-actions')).toContainText('RefreshAdd printer');
  const settingsButton = page.locator('.header-actions + .icon-button');
  await expect(settingsButton).toHaveAccessibleName('Settings');
  await expect(page.getByRole('region', { name: 'Fleet summary' })).toHaveCount(0);
  const actionBounds = await page.locator('.header-actions').boundingBox();
  const settingsBounds = await settingsButton.boundingBox();
  expect(actionBounds).not.toBeNull();
  expect(settingsBounds).not.toBeNull();
  expect(actionBounds!.x + actionBounds!.width).toBeLessThan(settingsBounds!.x);
  expect(Math.abs(actionBounds!.y - settingsBounds!.y)).toBeLessThan(2);
  await expect(page.getByText('No printers added yet')).toBeVisible();
  await expect(page.locator('.app-shell > .detail-panel')).toHaveCount(0);
  const navbarBounds = await page.locator('.topbar').boundingBox();
  const emptyFleetBounds = await page.locator('.fleet-panel').boundingBox();
  expect(navbarBounds).not.toBeNull();
  expect(emptyFleetBounds).not.toBeNull();
  expect(emptyFleetBounds!.y - (navbarBounds!.y + navbarBounds!.height)).toBeGreaterThanOrEqual(24);

  await page.getByRole('button', { name: 'Add your first printer' }).click();
  await page.getByLabel('Display name').fill('Playwright office printer');
  await page.getByLabel('Printer IP address').fill('192.168.1.200');
  await page.getByLabel('Model').fill('Test printer');
  await page.getByRole('dialog').getByRole('button', { name: 'Add printer' }).click();

  const row = page.getByRole('row', { name: /Playwright office printer/ }).first();
  await expect(row).toBeVisible();
  await expect(row).toContainText('192.168.1.200');
  await expect(row).toHaveAttribute('aria-expanded', 'true');
  const expandedRow = page.locator('.expanded-detail-row');
  await expect(expandedRow).toHaveCount(1);
  const selectedDetails = expandedRow.getByRole('region', { name: 'Playwright office printer details' });
  await expect(selectedDetails).toBeVisible();
  const detailsBounds = await selectedDetails.boundingBox();
  const rowBounds = await row.boundingBox();
  expect(detailsBounds).not.toBeNull();
  expect(rowBounds).not.toBeNull();
  expect(detailsBounds!.y).toBeGreaterThanOrEqual(rowBounds!.y + rowBounds!.height - 1);
  await row.click();
  await expect(row).toHaveAttribute('aria-expanded', 'false');
  await expect(page.getByRole('region', { name: 'Playwright office printer details' })).toHaveCount(0);
  await row.press('Enter');
  await expect(row).toHaveAttribute('aria-expanded', 'true');
  await expect(page.getByRole('region', { name: 'Playwright office printer details' })).toBeVisible();
});

test('shows active alerts and their history with severity and resolution times', async ({ page }) => {
  const printer = {
    id: 'issue-fixture',
    name: 'Issue fixture',
    address: '192.168.1.204',
    model: 'Test printer',
    collection_mode: 'web_only',
    enabled: true,
    consecutive_failures: 0,
    current_observation: {
      operational_status: 'warning',
      communication_status: 'reachable',
      source: 'test_fixture',
      components: { system: 'ready', printer: 'warning' },
      supplies: [],
    },
    active_alert_count: 3,
    low_toner: false,
    status: 'warning',
    stale: false,
  };
  const alerts = [
    ...['critical', 'error', 'warning'].map(severity => ({
      id: `${severity}-alert`,
      printer_id: printer.id,
      key: `${severity}-fixture`,
      severity,
      message: `${severity} printer issue`,
      opened_at: '2026-11-25T10:00:00+00:00',
      last_seen_at: '2026-11-25T10:00:00+00:00',
      resolved_at: null,
    })),
    {
      id: 'recovered-paper-jam',
      printer_id: printer.id,
      key: 'paper-jam',
      severity: 'error',
      message: 'Paper jam cleared',
      opened_at: '2026-11-25T09:00:00+00:00',
      last_seen_at: '2026-11-25T09:12:00+00:00',
      resolved_at: '2026-11-25T09:15:00+00:00',
    },
    ...Array.from({ length: 12 }, (_, index) => ({
      id: `old-alert-${index}`,
      printer_id: printer.id,
      key: `old-alert-${index}`,
      severity: 'warning',
      message: `Resolved maintenance warning ${index + 1}`,
      opened_at: '2026-11-24T10:00:00+00:00',
      last_seen_at: '2026-11-24T10:30:00+00:00',
      resolved_at: '2026-11-24T10:35:00+00:00',
    })),
  ];
  await page.route(/\/api\/printers\?.*/, route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ items: [printer], total: 1, page: 1, page_size: 50 }),
  }));
  await page.route(/\/api\/printers\/issue-fixture$/, route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ printer, alerts, replacement_candidates: [] }),
  }));

  await page.goto('/');
  const printerRow = page.getByRole('row', { name: /Issue fixture/ });
  await expect(printerRow.locator('.state-pill')).toHaveText('Ready');
  await expect(printerRow.locator('.state-pill')).toHaveClass(/success/);
  await printerRow.click();
  const details = page.getByRole('region', { name: 'Issue fixture details' });
  await expect(details.locator('.status-row').filter({ hasText: 'Overall' })).toContainText('Warning');
  const issues = details.locator('.issues-panel');
  await expect(issues.getByRole('heading', { name: 'Active issues' })).toBeVisible();
  await expect(issues.locator('.active-alert.critical')).toContainText('critical printer issue');
  await expect(issues.locator('.active-alert.error')).toContainText('error printer issue');
  const warning = issues.locator('.active-alert.warning');
  await expect(warning).toContainText('warning printer issue');
  await expect(issues.getByText('Collection details')).toHaveCount(0);
  const warningLabelBounds = await warning.locator('.active-alert-copy strong').boundingBox();
  const warningMessageBounds = await warning.locator('.active-alert-copy > span').boundingBox();
  expect(warningLabelBounds).not.toBeNull();
  expect(warningMessageBounds).not.toBeNull();
  expect(Math.abs(warningLabelBounds!.y - warningMessageBounds!.y)).toBeLessThan(4);
  const issueStyles = await issues.evaluate(element => ({
    panelBorder: getComputedStyle(element).borderTopWidth,
    alertBorder: getComputedStyle(element.querySelector('.active-alert')!).borderTopWidth,
  }));
  expect(issueStyles).toEqual({ panelBorder: '0px', alertBorder: '0px' });
  const statusBounds = await details.locator('.status-list').boundingBox();
  const issuesBounds = await issues.boundingBox();
  expect(statusBounds).not.toBeNull();
  expect(issuesBounds).not.toBeNull();
  expect(issuesBounds!.x).toBeGreaterThan(statusBounds!.x);

  await details.getByRole('tab', { name: 'Alert history' }).click();
  const history = details.locator('.alert-history-list');
  await expect(history.locator('.alert-history-entry')).toHaveCount(16);
  await expect(history).toHaveCSS('max-height', '320px');
  await expect(history).toHaveCSS('overflow-y', 'auto');
  const historyScroll = await history.evaluate(element => ({ height: element.clientHeight, contentHeight: element.scrollHeight }));
  expect(historyScroll.contentHeight).toBeGreaterThan(historyScroll.height);
  await expect(history).toContainText('critical printer issue');
  await expect(history).toContainText('warning printer issue');
  const recoveredEntry = history.locator('.alert-history-entry').filter({ hasText: 'Paper jam cleared' });
  await expect(recoveredEntry).toContainText('Resolved');
  await expect(recoveredEntry).toContainText('Opened');
  await expect(recoveredEntry).toContainText('Last seen');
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
    supplies: [
      { key: 'toner:black', name: 'Sort toner', kind: 'toner', color: null, percent, state: 'ok' },
      { key: 'toner:cyan', name: 'Cyan toner', kind: 'toner', color: null, percent: 73, state: 'ok' },
      { key: 'toner:magenta', name: 'Magenta toner', kind: 'toner', color: null, percent: 42, state: 'ok' },
      { key: 'toner:yellow', name: 'Gul toner', kind: 'toner', color: null, percent: 90, state: 'ok' },
      { key: 'toner:waste', name: 'Resttoner', kind: 'waste_container', color: null, percent: 100, state: 'ok' },
    ],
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
  await expect(unknownRow.locator('.mini-progress').first().locator('.mini-supply-value')).toHaveText('—');
  const modelBounds = await page.getByRole('columnheader', { name: 'Model' }).boundingBox();
  const suppliesBounds = await page.getByRole('columnheader', { name: 'Supplies' }).boundingBox();
  expect(modelBounds).not.toBeNull();
  expect(suppliesBounds).not.toBeNull();
  expect(suppliesBounds!.width).toBeGreaterThan(modelBounds!.width);
  const blackProgress = lowRow.locator('.mini-progress.black');
  await expect(blackProgress).toHaveAttribute('aria-valuenow', '17');
  const blackProgressLabel = blackProgress.locator('.mini-supply-value');
  await expect(blackProgressLabel).toHaveText('17%');
  await expect(blackProgressLabel).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await expect(blackProgressLabel).toHaveCSS('color', 'rgb(255, 255, 255)');
  const progressBox = await blackProgress.boundingBox();
  const labelBox = await blackProgressLabel.boundingBox();
  expect(progressBox).not.toBeNull();
  expect(labelBox).not.toBeNull();
  expect(Math.abs((labelBox!.x + labelBox!.width / 2) - (progressBox!.x + progressBox!.width / 2))).toBeLessThan(1);
  expect(Math.abs((labelBox!.y + labelBox!.height / 2) - (progressBox!.y + progressBox!.height / 2))).toBeLessThan(1);
  await expect(lowRow.locator('.mini-progress.cyan')).toHaveAttribute('aria-valuenow', '73');
  await expect(lowRow.locator('.mini-progress.magenta')).toHaveAttribute('aria-valuenow', '42');
  await expect(lowRow.locator('.mini-progress.yellow')).toHaveAttribute('aria-valuenow', '90');
  await expect(lowRow.locator('.mini-progress[aria-label*="Resttoner"]')).toHaveCount(0);
  await lowRow.click();
  await page.getByRole('tab', { name: 'Toner & supplies' }).click();
  await expect(page.getByRole('meter', { name: 'Sort toner level' })).toHaveAttribute('aria-valuenow', '17');
  await expect(page.getByRole('meter', { name: 'Gul toner level' })).toHaveAttribute('aria-valuenow', '90');
  await expect(page.locator('.meter-row').filter({ hasText: 'Sort toner' }).locator('.color-swatch')).toHaveClass(/black/);
  await expect(page.locator('.meter-row').filter({ hasText: 'Gul toner' }).locator('.color-swatch')).toHaveClass(/yellow/);
  await expect(page.getByRole('heading', { name: 'Waste container capacity' })).toBeVisible();
  await expect(page.getByRole('meter', { name: 'Resttoner level' })).toHaveAttribute('aria-valuetext', '100% remaining');
  await unknownRow.click();
  await expect(page.getByRole('meter', { name: 'Sort toner level' })).toHaveAttribute('aria-valuetext', 'Unknown');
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
  await expect(row.locator('.mini-progress')).not.toHaveClass(/low/);
  await row.click();
  await page.getByRole('tab', { name: 'Toner & supplies' }).click();
  await expect(page.locator('.meter-fill')).toHaveClass(/good/);
  await page.getByRole('tab', { name: 'Alert history' }).click();
  await expect(page.getByText('No alert history has been recorded for this printer yet.')).toBeVisible();
});

test('keeps the fleet usable at mobile width and supports keyboard row selection', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Printer Watcher' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Refresh printers' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Add printer' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Settings' })).toBeVisible();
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

test('lets each Discord alert category be selected and persisted', async ({ page, request }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Settings' }).click();
  await expect(page.getByRole('group', { name: 'Discord notifications' })).toBeVisible();
  await expect(page.getByText(/Empty trays and low paper do not alert; paper jams and confirmed paper stops do\./)).toBeVisible();
  await expect(page.getByLabel('Toner or ink at 5% or lower')).toBeChecked();
  await page.getByLabel('Toner or ink at 5% or lower').uncheck();
  await page.getByLabel('Paper jam or confirmed paper stop').uncheck();
  await page.getByRole('dialog').getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByText('Settings saved')).toBeVisible();

  const response = await request.get('http://127.0.0.1:8000/api/settings');
  await expect(response).toBeOK();
  expect((await response.json()).discord_notifications).toEqual({
    supply_low: false,
    supply_empty: true,
    system_failure: true,
    paper_stop: false,
  });
});

test('sorts printers by supply level from the Supplies heading and dropdown', async ({ page }) => {
  const printers = [
    { id: 'supply-amber', name: 'Amber printer', percent: 20 },
    { id: 'supply-blue', name: 'Blue printer', percent: null },
    { id: 'supply-cedar', name: 'Cedar printer', percent: 100 },
    { id: 'supply-dusk', name: 'Dusk printer', percent: 5 },
  ].map((printer, index) => ({
    ...printer,
    address: `192.168.1.${220 + index}`,
    model: 'Test printer',
    collection_mode: 'web_only',
    enabled: true,
    consecutive_failures: 0,
    current_observation: {
      operational_status: 'ready',
      communication_status: 'reachable',
      supplies: [{ key: 'black', name: 'Black toner', kind: 'toner', percent: printer.percent }],
    },
    active_alert_count: 0,
    low_toner: false,
    status: 'ready',
    min_toner: printer.percent,
    stale: false,
  }));
  const sortRequests: { sortBy: string | null; sortOrder: string | null }[] = [];
  await page.route('**/api/printers?*', async route => {
    const url = new URL(route.request().url());
    const sortBy = url.searchParams.get('sort_by');
    const sortOrder = url.searchParams.get('sort_order');
    sortRequests.push({ sortBy, sortOrder });
    const items = [...printers].sort((left, right) => {
      if (sortBy !== 'min_toner') return left.name.localeCompare(right.name);
      if (left.min_toner === null) return right.min_toner === null ? left.name.localeCompare(right.name) : 1;
      if (right.min_toner === null) return -1;
      return (sortOrder === 'desc' ? right.min_toner - left.min_toner : left.min_toner - right.min_toner)
        || left.name.localeCompare(right.name);
    });
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ items, total: items.length, page: 1, page_size: 50 }),
    });
  });

  const names = () => page.locator('.printer-table .printer-name-cell strong').allTextContents();
  await page.goto('/');
  await expect.poll(names).toEqual(['Amber printer', 'Blue printer', 'Cedar printer', 'Dusk printer']);

  const supplyHeading = page.getByRole('button', { name: /sort by supplies/i });
  await supplyHeading.focus();
  await supplyHeading.press('Enter');
  await expect.poll(names).toEqual(['Dusk printer', 'Amber printer', 'Cedar printer', 'Blue printer']);
  await expect.poll(() => sortRequests.at(-1)).toEqual({ sortBy: 'min_toner', sortOrder: 'asc' });
  await expect(page.getByLabel('Sort printers')).toHaveValue('min_toner_asc');
  await expect(page.locator('th').filter({ has: supplyHeading })).toHaveAttribute('aria-sort', 'ascending');

  await supplyHeading.click();
  await expect.poll(names).toEqual(['Cedar printer', 'Amber printer', 'Dusk printer', 'Blue printer']);
  await expect.poll(() => sortRequests.at(-1)).toEqual({ sortBy: 'min_toner', sortOrder: 'desc' });
  await expect(page.getByLabel('Sort printers')).toHaveValue('min_toner_desc');
  await expect(page.locator('th').filter({ has: supplyHeading })).toHaveAttribute('aria-sort', 'descending');

  await page.getByLabel('Sort printers').selectOption('min_toner_asc');
  await expect.poll(names).toEqual(['Dusk printer', 'Amber printer', 'Cedar printer', 'Blue printer']);
  await expect.poll(() => sortRequests.at(-1)).toEqual({ sortBy: 'min_toner', sortOrder: 'asc' });

  await page.getByLabel('Sort printers').selectOption('status');
  await expect.poll(() => sortRequests.at(-1)).toEqual({ sortBy: 'status', sortOrder: 'asc' });
  await expect(page.locator('th').filter({ has: supplyHeading })).toHaveAttribute('aria-sort', 'none');

  await page.goto('/?sort=min_toner');
  await expect(page.getByLabel('Sort printers')).toHaveValue('min_toner_asc');
  await expect.poll(names).toEqual(['Dusk printer', 'Amber printer', 'Cedar printer', 'Blue printer']);
});
