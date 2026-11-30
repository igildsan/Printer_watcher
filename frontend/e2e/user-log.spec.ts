import { expect, test } from '@playwright/test';
import type { LoggedInUser, UserLogEvent } from '../src/api';

test('shows the current control-panel user and each printer’s observed history', async ({ page }) => {
  const observedAt = '2026-11-27T10:00:00Z';
  let current: LoggedInUser = { status: 'signed_in', username: 'panel-user', observed_at: observedAt };
  const events: UserLogEvent[] = [
    { id: 1, username: 'panel-user', event: 'sign_in', observed_at: observedAt },
  ];
  const ricoh = {
    id: 'ricoh', name: 'Ricoh panel printer', address: '192.168.1.80',
    collection_mode: 'auto', enabled: true, consecutive_failures: 0,
    current_observation: {}, model: 'Ricoh IM C4510',
  };
  const other = { ...ricoh, id: 'other', name: 'Other panel printer', address: '192.168.1.81' };
  const empty = { items: [], page: 1, page_size: 50, total: 0 };
  await page.route('**/api/printers?*', route => route.fulfill({ json: {
    ...empty, items: [{ ...ricoh, logged_in_user: current }, other], total: 2,
  } }));
  await page.route('**/api/printers/ricoh', route => route.fulfill({ json: {
    printer: ricoh, alerts: [], replacement_candidates: [],
  } }));
  await page.route('**/api/printers/other', route => route.fulfill({ json: {
    printer: other, alerts: [], replacement_candidates: [],
  } }));
  await page.route('**/api/printers/ricoh/user-log?*', route => route.fulfill({ json: {
    ...empty, items: events, total: events.length,
  } }));
  await page.route('**/api/printers/other/user-log?*', route => route.fulfill({ json: empty }));
  await page.route('**/api/printers/ricoh/refresh', route => route.fulfill({ json: { status: 'queued' } }));

  await page.goto('/');
  await expect(page.getByRole('columnheader', { name: 'Logged-in user' })).toBeVisible();
  const ricohRow = page.getByRole('row').filter({ hasText: 'Ricoh panel printer' }).first();
  const otherRow = page.getByRole('row').filter({ hasText: 'Other panel printer' }).first();
  await expect(ricohRow.getByRole('cell', { name: 'panel-user', exact: true })).toBeVisible();
  await expect(otherRow.getByRole('cell', { name: 'Unavailable', exact: true })).toBeVisible();
  await ricohRow.getByText('Ricoh panel printer', { exact: true }).click();
  const tab = page.getByRole('tab', { name: 'User Log' });
  await tab.click();
  const panel = page.getByRole('tabpanel', { name: 'User Log' });
  await expect(panel.getByRole('table', { name: 'Observed user events' })).toBeVisible();
  await expect(panel.getByRole('row', { name: /panel-user Signed in/ })).toBeVisible();

  current = { status: 'signed_out', username: null, observed_at: observedAt };
  events.unshift({ id: 2, username: 'panel-user', event: 'sign_out', observed_at: observedAt });
  await page.getByRole('button', { name: 'Refresh printers' }).click();
  await expect(ricohRow.getByRole('cell', { name: 'No one signed in' })).toBeVisible();
  await expect(panel.getByText('No one signed in', { exact: true })).toBeVisible();
  await expect(panel.getByRole('row', { name: /panel-user Signed out/ })).toBeVisible();

  current = { status: 'unavailable', username: null, observed_at: null };
  await page.getByRole('button', { name: 'Refresh printers' }).click();
  await expect(ricohRow.getByRole('cell', { name: 'Unavailable' })).toBeVisible();
  await expect(panel.getByRole('row', { name: /panel-user Signed out/ })).toBeVisible();
  await otherRow.getByText('Other panel printer', { exact: true }).click();
  await expect(panel.getByText('No user events recorded on this page.')).toBeVisible();
  await expect(panel.getByText('panel-user')).toHaveCount(0);
});
