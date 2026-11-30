import { expect, test, type Page } from '@playwright/test';

const feedPath = '**/api/alerts/critical-active?all_types=true';
const matchesFeed = (response: { url: () => string }) => response.url().endsWith('/api/alerts/critical-active?all_types=true');
const jam = { id: 'jam', printer_name: 'Shipping printer', category: 'paper_stop', message: 'Paper jam in tray 2' };
const toner = { id: 'toner', printer_name: 'Shipping printer', category: 'supply_empty', message: 'Black toner is empty' };
const offline = { id: 'offline', printer_name: 'Lobby printer', category: 'system_failure', message: 'Printer is unreachable' };
const emptyTray = {
  id: 'empty-tray',
  printer_name: 'Lobby printer',
  category: null,
  notification_type: 'paper_empty',
  toast_enabled: false,
  message: 'Load paper in tray 2',
};

test('enables a previously silent warning for toasts only and remembers it after reload', async ({ page, request }) => {
  await request.patch('/api/settings', {
    data: { notification_preferences: { toast: { paper_empty: false }, discord: { paper_empty: false } } },
  });
  await page.clock.install();
  let items: object[] = [];
  await page.route(feedPath, async route => {
    const response = await request.get('/api/settings');
    const { toast_notification_overrides } = await response.json();
    await route.fulfill({ json: { items, toast_notification_overrides } });
  });
  const feed = () => page.waitForResponse(matchesFeed);
  const baseline = feed();
  await page.goto('/');
  await baseline;
  items = [emptyTray];
  const muted = feed();
  await page.clock.runFor(5_000);
  await muted;
  await expect(page.locator('.printer-toast').filter({ hasText: emptyTray.message })).toHaveCount(0);

  await page.setViewportSize({ width: 320, height: 640 });
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Monitor settings' });
  const toast = dialog.getByRole('checkbox', { name: 'Dashboard toasts: Paper tray is empty' });
  const discord = dialog.getByRole('checkbox', { name: 'Discord: Paper tray is empty' });
  await expect(toast).not.toBeChecked();
  await expect(discord).not.toBeChecked();
  await toast.focus();
  await page.keyboard.press('Space');
  await expect(toast).toBeChecked();
  await dialog.getByRole('button', { name: 'Save settings' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.locator('.printer-toast').filter({ hasText: emptyTray.message })).toHaveCount(0);

  const next = feed();
  items = [emptyTray, { ...emptyTray, id: 'new-tray', message: 'Load paper in tray 3' }];
  await page.clock.runFor(5_000);
  await next;
  await expect(page.locator('.printer-toast').filter({ hasText: 'Load paper in tray 3' })).toBeVisible();
  await expect(page.locator('.printer-toast').filter({ hasText: emptyTray.message })).toHaveCount(0);

  await page.reload();
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await expect(toast).toBeChecked();
  await expect(discord).not.toBeChecked();
  await toast.uncheck();
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await expect(toast).toBeChecked();
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  const occurrence = feed();
  items = [{ ...emptyTray, id: 'third-tray', message: 'Load paper in tray 4' }];
  await page.clock.runFor(5_000);
  await occurrence;
  const third = page.locator('.printer-toast').filter({ hasText: 'Load paper in tray 4' });
  await expect(third).toBeVisible();
  await request.patch('/api/settings', { data: { notification_preferences: { toast: { paper_empty: false } } } });
  const otherClient = feed();
  await page.clock.runFor(5_000);
  await otherClient;
  await expect(third).toHaveCount(0);
});

async function advancePoll(page: Page) {
  const response = page.waitForResponse(matchesFeed);
  await page.clock.runFor(5_000);
  await response;
}

test('alerts once for each new fleet issue and shows recurrences after recovery', async ({ page }) => {
  await page.clock.install();
  let items = [jam];
  let status = 200;
  await page.route(feedPath, route => route.fulfill({ status, json: { items } }));
  const baseline = page.waitForResponse(matchesFeed);
  await page.goto('/?q=unmatched');
  await baseline;
  await expect(page.getByLabel('Search printers')).toHaveValue('unmatched');
  const toasts = page.getByRole('region', { name: /Printer alerts/ });
  await expect(toasts.getByText(jam.message)).toHaveCount(0);

  items = [jam, toner, offline];
  await advancePoll(page);
  await expect(toasts.getByText('Empty toner or ink')).toBeVisible();
  await expect(toasts.getByText(toner.printer_name)).toBeVisible();
  await expect(toasts.getByText(offline.message)).toBeVisible();
  await toasts.getByRole('button', { name: /Dismiss empty toner or ink/i }).click();
  await page.mouse.move(0, 0);
  await page.getByLabel('Search printers').focus();
  status = 503;
  await advancePoll(page);
  status = 200;
  await advancePoll(page);
  await expect(toasts.getByText(toner.message)).toHaveCount(0);
  await expect(toasts.getByText(offline.message)).toHaveCount(0);

  items = [];
  await advancePoll(page);
  items = [{ ...jam, id: 'new-jam' }];
  await advancePoll(page);
  await expect(toasts.getByText(jam.message)).toBeVisible();
});

test('anchors toasts to the bottom right and pauses the countdown on hover', async ({ page }) => {
  await page.clock.install();
  let items: typeof jam[] = [];
  await page.route(feedPath, route => route.fulfill({ json: { items } }));
  const baseline = page.waitForResponse(matchesFeed);
  await page.goto('/');
  await baseline;
  items = [jam];
  await advancePoll(page);

  const toast = page.getByRole('listitem').filter({ hasText: jam.message });
  await expect(toast).toBeVisible();
  for (const viewport of [{ width: 1280, height: 720 }, { width: 320, height: 640 }]) {
    await page.setViewportSize(viewport);
    const box = (await toast.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(8);
    expect(viewport.width - box.x - box.width).toBeLessThanOrEqual(24);
    expect(viewport.height - box.y - box.height).toBeLessThanOrEqual(24);
  }

  const progress = toast.locator('.printer-toast-progress');
  await expect(progress).toHaveCSS('animation-timing-function', 'linear');
  await expect(progress).toHaveCSS('animation-duration', '8s');
  const initialWidth = (await progress.boundingBox())!.width;
  await expect.poll(async () => (await progress.boundingBox())!.width).toBeLessThan(initialWidth);
  await toast.hover();
  await expect(progress).toHaveCSS('animation-play-state', 'paused');
  await page.clock.runFor(9_000);
  await expect(toast).toBeVisible();
  await page.mouse.move(0, 0);
  await expect(progress).toHaveCSS('animation-play-state', 'running');
  await page.clock.runFor(8_000);
  await expect(toast).toHaveCount(0);
});

test('queues bursts and keeps keyboard dismissal available with reduced motion', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.clock.install();
  let items: typeof jam[] = [];
  await page.route(feedPath, route => route.fulfill({ json: { items } }));
  const baseline = page.waitForResponse(matchesFeed);
  await page.goto('/');
  await baseline;
  const queuedAlert = { ...jam, id: 'queued', message: 'Paper stop in tray 4' };
  items = [jam, toner, offline, queuedAlert];
  await advancePoll(page);

  const toasts = page.getByRole('region', { name: /Printer alerts/ });
  const cards = toasts.getByRole('listitem');
  await expect(cards).toHaveCount(3);
  await expect(toasts.getByText(queuedAlert.message)).toHaveCount(0);
  await expect(cards.first().locator('.printer-toast-progress')).toHaveCSS('animation-duration', '8s');
  await page.keyboard.press('F8');
  await expect(toasts.getByRole('list')).toBeFocused();
  const close = toasts.getByRole('button', { name: /Dismiss empty toner or ink/i });
  await close.focus();
  await close.press('Enter');
  await expect(toasts.getByText(queuedAlert.message)).toBeVisible();
  await expect(cards).toHaveCount(3);
});

test('previews the toast and chime from Settings without saving edits', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.setViewportSize({ width: 320, height: 640 });
  await page.route(feedPath, route => route.fulfill({ json: { items: [] } }));
  await page.addInitScript(() => {
    document.addEventListener('playing', () => {
      document.documentElement.dataset.previewChime = 'playing';
    }, true);
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  const settings = page.getByRole('dialog', { name: 'Monitor settings' });
  const interval = settings.getByLabel('Poll interval, seconds');
  await interval.fill('120');
  const footer = settings.locator('.dialog-actions');
  const sendTest = footer.getByRole('button', { name: 'Send test message' });
  const testToast = footer.getByRole('button', { name: 'Test alert toast' });
  await testToast.scrollIntoViewIfNeeded();
  const sendBox = (await sendTest.boundingBox())!;
  const toastBox = (await testToast.boundingBox())!;
  expect(toastBox.y).toBe(sendBox.y);
  expect(toastBox.x).toBeGreaterThan(sendBox.x);
  await testToast.click();

  const toast = page.locator('.printer-toast').filter({ hasText: 'Test printer alert' });
  await expect(toast).toBeVisible();
  const progress = toast.locator('.printer-toast-progress');
  const initialWidth = (await progress.boundingBox())!.width;
  await expect.poll(async () => (await progress.boundingBox())!.width).toBeLessThan(initialWidth);
  await expect(page.locator('html')).toHaveAttribute('data-preview-chime', 'playing');
  await expect(settings).toBeVisible();
  await expect(interval).toHaveValue('120');
});

test('keeps visual alerts when autoplay is blocked and plays the bundled chime after activation', async ({ page }) => {
  await page.addInitScript(() => {
    const play = HTMLMediaElement.prototype.play;
    let activated = false;
    document.addEventListener('click', () => { activated = true; }, true);
    HTMLMediaElement.prototype.play = function () {
      if (!activated) {
        return Promise.reject(new DOMException('Autoplay blocked', 'NotAllowedError'));
      }
      return play.call(this);
    };
    document.addEventListener('playing', () => {
      const count = Number(document.documentElement.dataset.chimes ?? 0);
      document.documentElement.dataset.chimes = String(count + 1);
    }, true);
  });
  await page.clock.install();
  let items: typeof jam[] = [];
  await page.route(feedPath, route => route.fulfill({ json: { items } }));
  const baseline = page.waitForResponse(matchesFeed);
  await page.goto('/');
  await baseline;
  items = [jam];
  await advancePoll(page);
  await expect(page.getByRole('listitem').filter({ hasText: jam.message })).toBeVisible();
  const enableSound = page.getByRole('button', { name: 'Enable alert sound' });
  await expect(enableSound).toBeVisible();
  await enableSound.click();
  await expect(page.locator('html')).toHaveAttribute('data-chimes', '1');
  await expect(enableSound).toHaveCount(0);
  await expect.poll(() => page.locator('audio').evaluate((audio: HTMLAudioElement) => audio.ended)).toBe(true);
  items = [jam, toner, offline];
  await advancePoll(page);
  await expect(page.locator('html')).toHaveAttribute('data-chimes', '2');
});
