import { expect, test } from '@playwright/test';

test.beforeEach(async ({ request }) => {
  await request.patch('http://127.0.0.1:8000/api/settings', {
    data: {
      poll_interval_seconds: 60,
      low_toner_threshold: 20,
      discord_notifications: { supply_low: true, supply_empty: true, system_failure: true, paper_stop: true },
      notification_preferences: { discord: { supply_low: true, paper_jam: true, paper_stop: true } },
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
  const toolbarActions = page.locator('.toolbar-actions');
  const refreshButton = toolbarActions.getByRole('button', { name: 'Refresh printers' });
  const addButton = toolbarActions.getByRole('button', { name: 'Add printer', exact: true });
  await expect(toolbarActions.getByRole('button', { name: 'Import CSV' })).toHaveCount(0);
  await expect(refreshButton).toBeVisible();
  await expect(addButton).toBeVisible();
  await expect(page.locator('.topbar').getByRole('button', { name: 'Notifications' })).toBeVisible();
  const settingsButton = page.getByRole('button', { name: 'Settings' });
  await expect(settingsButton).toHaveAccessibleName('Settings');
  await expect(page.getByRole('region', { name: 'Fleet summary' })).toHaveCount(0);
  const refreshBounds = await refreshButton.boundingBox();
  const addBounds = await addButton.boundingBox();
  const settingsBounds = await settingsButton.boundingBox();
  expect(refreshBounds).not.toBeNull();
  expect(addBounds).not.toBeNull();
  expect(settingsBounds).not.toBeNull();
  expect(refreshBounds!.x + refreshBounds!.width).toBeLessThan(addBounds!.x);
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
  await expect(row.locator('td').nth(4)).toHaveText('—');
  const expandedRow = page.locator('.expanded-detail-row');
  await expect(expandedRow).toHaveCount(1);
  const fleetColumns = await page.getByRole('columnheader', { includeHidden: true }).count();
  await expect(expandedRow.locator(':scope > td')).toHaveAttribute('colspan', String(fleetColumns));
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

test('moves focus into dialogs and navigates printer tabs with the keyboard', async ({ page }) => {
  await page.goto('/');
  const addButton = page.getByRole('button', { name: 'Add printer', exact: true });
  await addButton.click();
  const dialog = page.getByRole('dialog', { name: 'Add printer' });
  const nameInput = page.getByLabel('Display name');
  await expect(nameInput).toBeFocused();

  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(addButton).toBeFocused();

  await addButton.click();
  await page.getByLabel('Display name').fill('Keyboard navigation fixture');
  await page.getByLabel('Printer IP address').fill('192.168.1.201');
  await page.getByRole('dialog').getByRole('button', { name: 'Add printer' }).click();

  const details = page.getByRole('region', { name: 'Keyboard navigation fixture details' });
  const tabList = details.getByRole('tablist');
  const statusPanel = details.getByRole('tabpanel');
  const tabListBounds = await tabList.boundingBox();
  const statusPanelBounds = await statusPanel.boundingBox();
  expect(tabListBounds).not.toBeNull();
  expect(statusPanelBounds).not.toBeNull();
  expect(Math.abs(statusPanelBounds!.x - tabListBounds!.x)).toBeLessThan(2);
  expect(statusPanelBounds!.y).toBeGreaterThanOrEqual(tabListBounds!.y + tabListBounds!.height - 1);
  await expect(statusPanel).toContainText('Overall');
  const statusTab = details.getByRole('tab', { name: 'Status' });
  const suppliesTab = details.getByRole('tab', { name: 'Toner & supplies' });
  await statusTab.focus();
  await page.keyboard.press('ArrowRight');
  await expect(suppliesTab).toBeFocused();
  await expect(suppliesTab).toHaveAttribute('aria-selected', 'true');
  await expect(details.getByRole('tabpanel')).toContainText('Toner & ink');
});

test('removes duplicate detail actions and edits the printer from its detail tab', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Add printer', exact: true }).click();
  await page.getByLabel('Display name').fill('Details navigation fixture');
  await page.getByLabel('Printer IP address').fill('192.168.1.202');
  await page.getByRole('dialog').getByRole('button', { name: 'Add printer' }).click();

  const details = page.getByRole('region', { name: 'Details navigation fixture details' });
  await expect(details.getByText('SELECTED PRINTER')).toHaveCount(0);
  await expect(details.getByRole('link', { name: /Open device/ })).toHaveCount(0);
  await expect(details.getByRole('button', { name: 'Archive' })).toHaveCount(0);

  const editTab = details.getByRole('tab', { name: 'Edit' });
  await expect(editTab).toBeVisible();
  await editTab.click();
  await expect(editTab).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('dialog', { name: 'Edit printer' })).toHaveCount(0);
  const editForm = details.locator('form.detail-edit-form');
  await expect(editForm.getByLabel('Display name')).toHaveValue('Details navigation fixture');
  const printerFields = editForm.getByRole('group', { name: 'Printer details' });
  const connectionFields = editForm.getByRole('group', { name: 'Connection settings' });
  await expect(connectionFields.getByLabel('SNMP community')).toHaveAccessibleDescription('Leave blank to keep the current value.');
  const tabbarBounds = await details.locator('.detail-tabbar').boundingBox();
  const editFormBounds = await editForm.boundingBox();
  expect(tabbarBounds).not.toBeNull();
  expect(editFormBounds).not.toBeNull();
  expect(editFormBounds!.y).toBeGreaterThanOrEqual(tabbarBounds!.y + tabbarBounds!.height);

  for (const width of [1440, 1024, 768, 320]) {
    await page.setViewportSize({ width, height: 900 });
    const printerBounds = (await printerFields.boundingBox())!;
    const connectionBounds = (await connectionFields.boundingBox())!;
    const formBounds = (await editForm.boundingBox())!;
    expect(formBounds.x).toBeGreaterThanOrEqual(0);
    expect(formBounds.x + formBounds.width).toBeLessThanOrEqual(width);
    if (width === 320) {
      expect(connectionBounds.y).toBeGreaterThanOrEqual(printerBounds.y + printerBounds.height);
      await expect(editTab).toBeInViewport();
    } else {
      expect(connectionBounds.x).toBeGreaterThanOrEqual(printerBounds.x + printerBounds.width);
    }
  }

  await editForm.getByLabel('Display name').fill('Updated navigation fixture');
  await editForm.getByRole('button', { name: 'Save changes' }).click();
  const updatedDetails = page.getByRole('region', { name: 'Updated navigation fixture details' });
  await expect(updatedDetails).toBeVisible();
  await expect(updatedDetails.getByRole('tab', { name: 'Status' })).toHaveAttribute('aria-selected', 'true');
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
  await page.goto('/');
  for (const width of [320, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: width === 320 ? 640 : 844 });
    await expect(page.getByRole('heading', { name: 'Printer Watcher' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Refresh printers' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Add printer' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Settings' })).toBeVisible();
    await expect(page.locator('body')).toHaveJSProperty('scrollWidth', await page.locator('body').evaluate(element => element.clientWidth));

    if (width === 320) {
      await page.getByRole('button', { name: 'Settings' }).click();
      const settingsDialog = page.getByRole('dialog', { name: 'Monitor settings' });
      await expect(settingsDialog).toBeVisible();
      expect(await settingsDialog.evaluate(element => element.scrollHeight > element.clientHeight)).toBeTruthy();
      await settingsDialog.evaluate(element => { element.scrollTop = element.scrollHeight; });
      await expect(settingsDialog.getByRole('button', { name: 'Save settings' })).toBeInViewport();
      await page.keyboard.press('Escape');
      await expect(settingsDialog).toBeHidden();
    }
  }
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

test('lets individual Discord alerts be selected and persisted', async ({ page, request }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Settings' }).click();
  const dialog = page.getByRole('dialog', { name: 'Monitor settings' });
  await expect(dialog.getByRole('heading', { name: 'Alert notifications' })).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Close dialog' })).toHaveCount(0);
  const toner = dialog.getByRole('table', { name: 'Toner & ink' });
  const paper = dialog.getByRole('table', { name: 'Paper & trays' });
  const tonerThreshold = toner.getByRole('checkbox', { name: 'Discord: Toner or ink at 5% or lower' });
  await expect(tonerThreshold).toBeChecked();
  await tonerThreshold.uncheck();
  await paper.getByRole('checkbox', { name: 'Discord: Paper jam', exact: true }).uncheck();
  await page.getByRole('dialog').getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByText('Settings saved')).toBeVisible();

  const response = await request.get('http://127.0.0.1:8000/api/settings');
  await expect(response).toBeOK();
  const { notification_types } = await response.json();
  expect(notification_types).toEqual(expect.arrayContaining([
    expect.objectContaining({ key: 'supply_low', discord: false, toast: false }),
    expect.objectContaining({ key: 'supply_empty', discord: true, toast: true }),
    expect.objectContaining({ key: 'paper_jam', discord: false, toast: true }),
    expect.objectContaining({ key: 'paper_stop', discord: true, toast: true }),
  ]));
});

test('configures standard alerts from their category before they are reported', async ({ page, request }) => {
  await request.patch('/api/settings', {
    data: { notification_preferences: { discord: { snmp_30208: false }, toast: { snmp_30208: false } } },
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Monitor settings' });
  await expect(dialog.getByRole('searchbox', { name: 'Search alert types' })).toHaveCount(0);
  await expect(dialog.getByRole('button', { name: 'Show all standard alert types' })).toHaveCount(0);
  const category = dialog.getByRole('button', { name: 'Finishing equipment', exact: true });
  await expect(category).toHaveAttribute('aria-expanded', 'false');
  await category.press('Enter');
  const finishing = dialog.getByRole('table', { name: 'Finishing equipment' });
  await expect(finishing.getByRole('checkbox', { name: 'Discord: Stapler recoverable failure' })).toHaveAttribute('aria-checked', 'mixed');
  const discord = finishing.getByRole('checkbox', { name: 'Discord: Stapler jam' });
  const toast = finishing.getByRole('checkbox', { name: 'Dashboard toasts: Stapler jam' });
  await expect(discord).not.toBeChecked();
  await toast.check();
  await category.click();
  await expect(finishing).toBeHidden();
  await dialog.getByRole('button', { name: 'Save settings' }).click();
  await expect(dialog).toHaveCount(0);
  await page.reload();
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await category.click();
  await expect(toast).toBeChecked();
  await expect(discord).not.toBeChecked();
});

test('sorts every printer column in both directions and keeps the clicked header focused', async ({ page }) => {
  const printers = [
    { id: 'printer-alpha', name: 'Alpha printer', address: '192.168.1.10', model: 'Zeta', status: 'ready', stale: false, activity: 'printing', min_toner: 20, low_toner: false, active_alert_count: 0, last_error: null, last_seen: '2026-11-26T08:00:00Z' },
    { id: 'printer-beta', name: 'Beta printer', address: '192.168.1.2', model: 'Alpha', status: 'warning', stale: false, activity: 'sleeping', min_toner: null, low_toner: true, active_alert_count: 0, last_error: null, last_seen: null },
    { id: 'printer-gamma', name: 'Gamma printer', address: '192.168.1.100', model: 'beta', status: 'unreachable', stale: false, activity: null, min_toner: 100, low_toner: false, active_alert_count: 2, last_error: null, last_seen: '2026-11-26T10:00:00Z' },
    { id: 'printer-delta', name: 'Delta printer', address: '192.168.1.9', model: 'alpha', status: 'sleeping', stale: false, activity: 'warming_up', min_toner: 5, low_toner: false, active_alert_count: 0, last_error: 'Paper jam', last_seen: '2026-11-26T09:00:00Z' },
  ].map(printer => ({
    ...printer,
    collection_mode: 'web_only',
    enabled: true,
    consecutive_failures: 0,
    current_observation: {
      operational_status: printer.status,
      communication_status: printer.status === 'unreachable' ? 'unreachable' : 'reachable',
      components: { system: printer.status },
      last_error: printer.last_error,
      last_success_at: printer.last_seen,
      supplies: [{ key: 'black', name: 'Black toner', kind: 'toner', percent: printer.min_toner }],
    },
  }));
  const sortRequests: { sortBy: string | null; sortOrder: string | null }[] = [];
  await page.route('**/api/printers?*', async route => {
    const url = new URL(route.request().url());
    const sortBy = url.searchParams.get('sort_by');
    const sortOrder = url.searchParams.get('sort_order');
    sortRequests.push({ sortBy, sortOrder });
    const search = url.searchParams.get('search')?.trim().toLocaleLowerCase() ?? '';
    const attentionNeeded = url.searchParams.get('attention_needed') === 'true';

    const getSortValue = (printer: typeof printers[number]) => {
      if (sortBy === 'address') return printer.address.split('.').reduce((value, part) => value * 256 + Number(part), 0);
      if (sortBy === 'model') return printer.model.toLocaleLowerCase();
      if (sortBy === 'activity') {
        if (printer.stale || printer.status === 'unreachable' || !printer.activity) return null;
        return ({ idle: 'Idle', printing: 'Printing', sleeping: 'Sleeping', warming_up: 'Warming up' } as Record<string, string>)[printer.activity] ?? null;
      }
      if (sortBy === 'system_status') {
        if (printer.stale) return 'Stale';
        if (printer.status === 'unreachable') return 'Offline';
        return ({ ready: 'Ready', warning: 'Warning', sleeping: 'Sleeping' } as Record<string, string>)[printer.status] ?? printer.status;
      }
      if (sortBy === 'current_issue') {
        if (printer.last_error) return [3, printer.last_error.toLocaleLowerCase()];
        if (printer.active_alert_count) return [2, printer.active_alert_count];
        if (printer.low_toner) return [1, printer.min_toner ?? 0];
        return [0, ''];
      }
      if (sortBy === 'min_toner') return printer.min_toner;
      if (sortBy === 'last_seen') return printer.last_seen ? Date.parse(printer.last_seen) : null;
      return printer.name.toLocaleLowerCase();
    };
    const compareValues = (left: unknown, right: unknown) => {
      if (Array.isArray(left) && Array.isArray(right)) {
        return Number(left[0]) - Number(right[0]) || String(left[1]).localeCompare(String(right[1]), undefined, { sensitivity: 'base' });
      }
      if (typeof left === 'number' && typeof right === 'number') return left - right;
      return String(left).localeCompare(String(right), undefined, { sensitivity: 'base' });
    };
    const items = printers.filter(printer => {
      const searchableText = `${printer.name} ${printer.address} ${printer.model}`.toLocaleLowerCase();
      return (!search || searchableText.includes(search))
        && (!attentionNeeded || printer.low_toner || printer.active_alert_count > 0);
    }).sort((left, right) => {
      const leftValue = getSortValue(left);
      const rightValue = getSortValue(right);
      if (leftValue === null) return rightValue === null ? left.name.localeCompare(right.name) : 1;
      if (rightValue === null) return -1;
      const direction = sortOrder === 'desc' ? -1 : 1;
      return direction * compareValues(leftValue, rightValue)
        || left.name.localeCompare(right.name, undefined, { sensitivity: 'base' });
    });
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ items, total: items.length, page: 1, page_size: 50 }),
    });
  });

  const names = () => page.locator('.printer-table .printer-name-cell strong').allTextContents();
  const sortColumns = [
    { label: 'Printer', key: 'name', asc: ['Alpha printer', 'Beta printer', 'Delta printer', 'Gamma printer'], desc: ['Gamma printer', 'Delta printer', 'Beta printer', 'Alpha printer'] },
    { label: 'Address', key: 'address', asc: ['Beta printer', 'Delta printer', 'Alpha printer', 'Gamma printer'], desc: ['Gamma printer', 'Alpha printer', 'Delta printer', 'Beta printer'] },
    { label: 'Model', key: 'model', asc: ['Beta printer', 'Delta printer', 'Gamma printer', 'Alpha printer'], desc: ['Alpha printer', 'Gamma printer', 'Beta printer', 'Delta printer'] },
    { label: 'System status', key: 'system_status', asc: ['Gamma printer', 'Alpha printer', 'Delta printer', 'Beta printer'], desc: ['Beta printer', 'Delta printer', 'Alpha printer', 'Gamma printer'] },
    { label: 'Activity', key: 'activity', asc: ['Alpha printer', 'Beta printer', 'Delta printer', 'Gamma printer'], desc: ['Delta printer', 'Beta printer', 'Alpha printer', 'Gamma printer'] },
    { label: 'Current issue', key: 'current_issue', asc: ['Alpha printer', 'Beta printer', 'Gamma printer', 'Delta printer'], desc: ['Delta printer', 'Gamma printer', 'Beta printer', 'Alpha printer'] },
    { label: 'Supplies', key: 'min_toner', asc: ['Delta printer', 'Alpha printer', 'Gamma printer', 'Beta printer'], desc: ['Gamma printer', 'Alpha printer', 'Delta printer', 'Beta printer'] },
    { label: 'Last seen', key: 'last_seen', asc: ['Alpha printer', 'Delta printer', 'Gamma printer', 'Beta printer'], desc: ['Gamma printer', 'Delta printer', 'Alpha printer', 'Beta printer'] },
  ];

  await page.goto('/');
  await expect.poll(names).toEqual(sortColumns[0].asc);
  await expect(page.getByLabel('Sort printers')).toHaveCount(0);
  const printerRow = (name: string) => page.locator('.printer-table tbody tr:not(.expanded-detail-row)').filter({ hasText: name });
  await expect(printerRow('Alpha printer').locator('td').nth(4)).toHaveText('Printing');
  await expect(printerRow('Beta printer').locator('td').nth(4)).toHaveText('Sleeping');
  await expect(printerRow('Delta printer').locator('td').nth(4)).toHaveText('Warming up');
  await expect(printerRow('Gamma printer').locator('td').nth(4)).toHaveText('—');

  const printerHeading = page.getByRole('button', { name: /^Sort by Printer/ });
  await printerHeading.focus();
  await printerHeading.press('Enter');
  await expect.poll(names).toEqual(sortColumns[0].desc);
  await expect(printerHeading).toBeFocused();
  await printerHeading.press('Enter');
  await expect.poll(names).toEqual(sortColumns[0].asc);

  for (const column of sortColumns.slice(1)) {
    const heading = page.getByRole('button', { name: new RegExp(`^Sort by ${column.label}`) });
    await heading.focus();
    await heading.click();
    await expect.poll(names).toEqual(column.asc);
    await expect.poll(() => sortRequests.at(-1)).toEqual({ sortBy: column.key, sortOrder: 'asc' });
    await expect(heading).toBeFocused();
    await expect(page.locator('th').filter({ has: heading })).toHaveAttribute('aria-sort', 'ascending');
    await expect(page.locator('th').filter({ has: heading }).locator('svg')).toHaveCount(1);
    expect(new URL(page.url()).searchParams.get('sort')).toBe(column.key);
    expect(new URL(page.url()).searchParams.get('sort_order')).toBe('asc');

    await heading.click();
    await expect.poll(names).toEqual(column.desc);
    await expect.poll(() => sortRequests.at(-1)).toEqual({ sortBy: column.key, sortOrder: 'desc' });
    await expect(heading).toBeFocused();
    await expect(page.locator('th').filter({ has: heading })).toHaveAttribute('aria-sort', 'descending');
    expect(new URL(page.url()).searchParams.get('sort_order')).toBe('desc');
  }

  await page.goto('/?sort=min_toner');
  await expect.poll(names).toEqual(sortColumns[6].asc);
  await page.goto('/?sort=not-a-column&sort_order=desc');
  await expect.poll(names).toEqual(sortColumns[0].asc);
  await expect.poll(() => sortRequests.at(-1)).toEqual({ sortBy: 'name', sortOrder: 'asc' });

  await page.goto('/?sort=status&sort_order=desc');
  await expect.poll(() => sortRequests.at(-1)).toEqual({ sortBy: 'system_status', sortOrder: 'desc' });
  await expect(page.getByRole('button', { name: /^Sort by System status, currently descending/ })).toBeVisible();
  await page.goto('/?sort=last_poll_at');
  await expect.poll(() => sortRequests.at(-1)).toEqual({ sortBy: 'last_seen', sortOrder: 'asc' });

  await page.goto('/?q=printer&attention=1&printer=printer-beta');
  await expect.poll(names).toEqual(['Beta printer', 'Gamma printer']);
  await expect(page.getByLabel('Search printers')).toHaveValue('printer');
  await expect(page.getByRole('button', { name: /Needs attention/ })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('tr[aria-selected="true"]')).toHaveCount(1);
  const filteredAddressHeading = page.getByRole('button', { name: /^Sort by Address/ });
  await filteredAddressHeading.click();
  await expect.poll(() => sortRequests.at(-1)).toEqual({ sortBy: 'address', sortOrder: 'asc' });
  await expect(page.locator('tr[aria-selected="true"]')).toHaveCount(1);
  const preservedParams = new URL(page.url()).searchParams;
  expect(preservedParams.get('q')).toBe('printer');
  expect(preservedParams.get('attention')).toBe('1');
  expect(preservedParams.get('printer')).toBe('printer-beta');
  expect(preservedParams.get('sort')).toBe('address');
});
