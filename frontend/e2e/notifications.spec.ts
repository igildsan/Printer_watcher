import { expect, test, type Page } from '@playwright/test';

const feedPath = '**/api/alerts/critical-active?all_types=true';
const isFeed = (response: { url: () => string }) => response.url().endsWith('/api/alerts/critical-active?all_types=true');

function warning(id: string) {
  return { id, printer_name: 'Shipping printer', category: 'paper_stop', message: `Paper jam ${id}` };
}

async function mockFeed(page: Page, baseline = [warning('baseline')]) {
  await page.clock.install();
  let items = baseline;
  await page.route(feedPath, route => route.fulfill({ json: { items } }));
  const initialPoll = page.waitForResponse(isFeed);
  await page.goto('/');
  await initialPoll;
  return async (next: typeof baseline, elapsed = 5_000) => {
    items = next;
    const poll = page.waitForResponse(isFeed);
    await page.clock.runFor(elapsed);
    await poll;
  };
}

test('opens the notifications dropdown with keyboard and pointer at mobile width', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await mockFeed(page);
  const bell = page.getByRole('button', { name: 'Notifications' });
  const dropdown = page.getByRole('dialog', { name: 'Notifications' });
  const settings = page.getByRole('button', { name: 'Settings', exact: true });

  for (const width of [1280, 320]) {
    await page.setViewportSize({ width, height: 640 });
    const bellBox = (await bell.boundingBox())!;
    const settingsBox = (await settings.boundingBox())!;
    const gap = bellBox.x - (settingsBox.x + settingsBox.width);
    expect(gap).toBeGreaterThanOrEqual(0);
    expect(gap).toBeLessThanOrEqual(4);
  }

  await bell.focus();
  await page.keyboard.press('Enter');
  await expect(bell).toHaveAttribute('aria-expanded', 'true');
  await expect(dropdown.getByText('No recent warnings')).toBeVisible();
  const box = (await dropdown.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(8);
  expect(box.x + box.width).toBeLessThanOrEqual(312);

  await page.keyboard.press('Escape');
  await expect(dropdown).toBeHidden();
  await expect(bell).toBeFocused();
  await bell.click();
  await page.locator('footer').getByText('Data stored locally').click();
  await expect(dropdown).toBeHidden();

  await bell.click();
  await settings.click();
  await expect(dropdown).toBeHidden();
  await expect(page.getByRole('dialog', { name: 'Monitor settings' })).toBeVisible();
});

test('counts unread warnings and clears the badge when the list is opened', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  const poll = await mockFeed(page, []);
  const bell = page.getByRole('button', { name: 'Notifications' });
  const badge = bell.locator('.notification-badge');
  const dropdown = page.getByRole('dialog', { name: 'Notifications' });
  const first = warning('first');
  const second = warning('second');
  const third = warning('third');

  await expect(badge).toBeHidden();
  await poll([first]);
  await expect(badge).toHaveText('1');
  await expect(bell).toHaveAccessibleDescription('1 unread warning');
  await poll([first, second]);
  await expect(badge).toHaveText('2');
  await expect(bell).toHaveAccessibleDescription('2 unread warnings');

  const bellBox = (await bell.boundingBox())!;
  const badgeBox = (await badge.boundingBox())!;
  expect(badgeBox.x).toBeGreaterThan(bellBox.x + bellBox.width / 2);
  expect(badgeBox.x + badgeBox.width).toBeLessThanOrEqual(bellBox.x + bellBox.width);
  expect(badgeBox.y).toBeGreaterThanOrEqual(bellBox.y);
  expect(badgeBox.y + badgeBox.height).toBeLessThan(bellBox.y + bellBox.height);

  await bell.press('Enter');
  await expect(badge).toBeHidden();
  await expect(dropdown.getByRole('listitem')).toHaveCount(2);
  await poll([first, second, third]);
  await expect(dropdown.getByText(third.message)).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dropdown).toBeHidden();
  await expect(badge).toBeHidden();

  await poll([warning('fourth')]);
  await expect(badge).toHaveText('1');
  await bell.click();
  await expect(badge).toBeHidden();
  await expect(dropdown.getByRole('listitem')).toHaveCount(4);
});

test('persists unread warnings across reloads and clears them across tabs', async ({ page, context }) => {
  const poll = await mockFeed(page, []);
  const alert = warning('shared');
  const bell = page.getByRole('button', { name: 'Notifications' });
  const badge = bell.locator('.notification-badge');
  const otherTab = await context.newPage();
  await mockFeed(otherTab, [alert]);
  const otherBell = otherTab.getByRole('button', { name: 'Notifications' });
  const otherBadge = otherBell.locator('.notification-badge');

  await poll([alert]);
  await expect(badge).toHaveText('1');
  await expect(otherBadge).toHaveText('1');
  await page.reload();
  await expect(badge).toHaveText('1');
  await otherBell.click();
  await expect(otherBadge).toBeHidden();
  await expect(badge).toBeHidden();
  await page.reload();
  await expect(bell).toBeVisible();
  await expect(badge).toBeHidden();
  await bell.click();
  await expect(page.getByRole('dialog', { name: 'Notifications' }).getByText(alert.message)).toBeVisible();
});

test('remembers displayed warnings after dismissal, recovery, and reload', async ({ page }) => {
  const baseline = warning('baseline');
  const poll = await mockFeed(page, [baseline]);
  const bell = page.getByRole('button', { name: 'Notifications' });
  const dropdown = page.getByRole('dialog', { name: 'Notifications' });
  const toasts = page.getByRole('region', { name: /Printer alerts/ });
  const oldest = warning('first');
  const second = warning('second');
  const third = warning('third');
  const queued = warning('queued');
  const muted = { ...warning('muted'), toast_enabled: false };

  await bell.click();
  await poll([baseline, oldest, second, third, queued, muted]);
  const history = dropdown.getByRole('listitem');
  await expect(history).toHaveCount(3);
  await expect(history.first()).toContainText(third.message);
  await expect(history.last()).toContainText(oldest.message);
  await expect(history.first()).toContainText(third.printer_name);
  await expect(history.first()).toContainText('Paper stop');
  await expect(history.first().locator('time')).toHaveAttribute('datetime', /T/);
  await expect(dropdown.getByText(queued.message)).toHaveCount(0);

  await page.keyboard.press('Escape');
  await expect(dropdown).toBeHidden();
  await expect(bell).toBeFocused();
  const firstToast = toasts.getByRole('listitem').filter({ hasText: oldest.message });
  await firstToast.getByRole('button', { name: /Dismiss paper stop/i }).click();
  await expect(toasts.getByText(queued.message)).toBeVisible();
  await bell.click();
  await expect(history).toHaveCount(4);
  await expect(history.first()).toContainText(queued.message);
  await expect(history.last()).toContainText(oldest.message);
  await page.keyboard.press('Escape');
  await page.mouse.move(0, 0);
  await poll([], 9_000);
  await expect(toasts.getByText(queued.message)).toHaveCount(0);

  // Seeing the same alert identity again should not duplicate its history entry.
  await poll([oldest]);
  await expect(toasts.getByText(oldest.message)).toBeVisible();
  await bell.click();
  await expect(history).toHaveCount(4);
  await expect(history.first()).toContainText(queued.message);

  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  const settings = page.getByRole('dialog', { name: 'Monitor settings' });
  await settings.getByRole('button', { name: 'Test alert toast' }).click();
  await expect(page.locator('.printer-toast').getByText('Test printer alert')).toBeVisible();
  await page.reload();
  await bell.click();
  await expect(history).toHaveCount(4);
  await expect(history.first()).toContainText(queued.message);
  await expect(history.last()).toContainText(oldest.message);
  for (const message of [baseline.message, muted.message, 'Test printer alert']) {
    await expect(dropdown.getByText(message)).toHaveCount(0);
  }
});

test('keeps the latest 10 warnings', async ({ page }) => {
  const poll = await mockFeed(page, []);
  const warnings = Array.from({ length: 11 }, (_, index) => warning(String(index + 1).padStart(2, '0')));
  const toasts = page.getByRole('region', { name: /Printer alerts/ });
  const dismiss = toasts.getByRole('button', { name: /Dismiss paper stop/i });
  await poll(warnings);
  for (const alert of warnings.slice(0, -1)) {
    const toast = toasts.getByRole('listitem').filter({ hasText: alert.message });
    await toast.getByRole('button').click();
  }
  await expect(dismiss).toHaveCount(1);
  const bell = page.getByRole('button', { name: 'Notifications' });
  await expect(bell.locator('.notification-badge')).toHaveText('10');
  await bell.click();
  const dropdown = page.getByRole('dialog', { name: 'Notifications' });
  const history = dropdown.getByRole('listitem');
  await expect(history).toHaveCount(10);
  await expect(history.first()).toContainText(warnings[10].message);
  await expect(history.last()).toContainText(warnings[1].message);
  await expect(dropdown.getByText(warnings[0].message, { exact: true })).toHaveCount(0);
});

test('shows only the latest 10 warnings from previously saved history', async ({ page }) => {
  await page.addInitScript(() => {
    const entries = Array.from({ length: 20 }, (_, index) => ({
      key: String(index),
      title: 'Paper stop',
      printer: 'Shipping printer',
      message: `Saved warning ${index + 1}`,
      shownAt: Date.UTC(2026, 0, 1, 0, index),
    }));
    localStorage.setItem('printer-watcher:notification-history:v1', JSON.stringify(entries));
  });
  await mockFeed(page, []);
  const bell = page.getByRole('button', { name: 'Notifications' });
  await expect(bell.locator('.notification-badge')).toBeHidden();
  await bell.click();
  const history = page.getByRole('dialog', { name: 'Notifications' }).getByRole('listitem');
  await expect(history).toHaveCount(10);
  await expect(history.first()).toContainText('Saved warning 20');
  await expect(history.last()).toContainText('Saved warning 11');
});

test('dismisses individual warnings from saved history', async ({ page }) => {
  const poll = await mockFeed(page, []);
  const first = warning('first');
  const second = warning('second');
  await poll([first, second]);
  const bell = page.getByRole('button', { name: 'Notifications' });
  const dropdown = page.getByRole('dialog', { name: 'Notifications' });
  const dismissFirst = dropdown.getByRole('button', { name: `Dismiss warning: ${first.message}` });

  await bell.click();
  await dismissFirst.press('Enter');
  await expect(dropdown).toBeFocused();
  await expect(dropdown.getByRole('listitem')).toHaveCount(1);
  await expect(dropdown.getByText(first.message)).toHaveCount(0);

  await page.reload();
  await bell.click();
  await expect(dropdown.getByRole('listitem')).toHaveCount(1);
  await expect(dropdown.getByText(second.message)).toBeVisible();
  await dropdown.getByRole('button', { name: `Dismiss warning: ${second.message}` }).click();
  await expect(dropdown.getByText('No recent warnings')).toBeVisible();
});
