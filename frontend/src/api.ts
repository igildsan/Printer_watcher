export type Supply = {
  key: string;
  name: string;
  kind: string;
  color?: string | null;
  percent?: number | null;
  state?: string;
  part_number?: string | null;
  serial_number?: string | null;
};

export type LoggedInUser = {
  status: 'signed_in' | 'signed_out' | 'unavailable';
  username: string | null;
  observed_at: string | null;
};

export type UserLogEvent = {
  id: number;
  username: string;
  event: 'sign_in' | 'sign_out';
  observed_at: string;
};

export type Printer = {
  id: string;
  name: string;
  address: string;
  location?: string | null;
  model?: string | null;
  collection_mode: string;
  web_adapter?: string | null;
  enabled: boolean;
  last_poll_at?: string | null;
  consecutive_failures: number;
  current_observation: {
    operational_status?: string;
    communication_status?: string;
    source?: string;
    supplies?: Supply[];
    components?: Record<string, string>;
    last_success_at?: string;
    last_error?: string;
    section_updated_at?: Record<string, string>;
  };
  active_alert_count?: number;
  low_toner?: boolean;
  status?: string;
  activity?: 'idle' | 'printing' | 'sleeping' | 'warming_up' | null;
  logged_in_user?: LoggedInUser;
  min_toner?: number | null;
  stale?: boolean;
};

export type Alert = {
  id: string;
  printer_id: string;
  key: string;
  severity: string;
  message: string;
  opened_at: string;
  last_seen_at: string;
  resolved_at: string | null;
};

export type CriticalAlert = {
  id: string;
  printer_name: string;
  category: 'paper_stop' | 'supply_empty' | 'system_failure' | 'supply_low' | null;
  message: string;
  notification_type?: string;
  toast_enabled?: boolean;
};
export type CriticalAlertFeed = {
  items: CriticalAlert[];
  toast_notification_overrides?: Record<string, boolean>;
};

export type Candidate = {
  id: string;
  printer_id: string;
  supply_key: string;
  evidence: Record<string, unknown>;
  status: string;
  created_at: string;
};

export type Replacement = {
  id: string;
  printer_id: string;
  supply_key: string;
  supply_name: string;
  replaced_at: string;
  note?: string | null;
};

export type Page<T> = { items: T[]; total: number; page: number; page_size: number };
export type DiscordNotificationPreferences = {
  supply_low: boolean;
  supply_empty: boolean;
  system_failure: boolean;
  paper_stop: boolean;
};
export type NotificationType = {
  key: string;
  label: string;
  severity: 'warning' | 'error' | 'critical' | null;
  discord: boolean | null;
  toast: boolean | null;
};
export type Settings = {
  poll_interval_seconds: number;
  low_toner_threshold: number;
  discord_configured: boolean;
  discord_notifications: DiscordNotificationPreferences;
  notification_types: NotificationType[];
  toast_notification_overrides: Record<string, boolean>;
};

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(path, options);
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const message = body?.error?.message ?? body?.detail?.message ?? `Request failed (${response.status})`;
    throw new Error(message);
  }
  return body as T;
}

export const api = {
  listCriticalAlerts: () => request<CriticalAlertFeed>('/api/alerts/critical-active?all_types=true'),
  listPrinters: (params: URLSearchParams) => request<Page<Printer>>(`/api/printers?${params}`),
  getPrinter: (id: string) => request<{ printer: Printer; alerts: Alert[]; replacement_candidates: Candidate[] }>(`/api/printers/${id}`),
  userLog: (id: string, page: number) => request<Page<UserLogEvent>>(`/api/printers/${id}/user-log?page=${page}`),
  addPrinter: (input: Record<string, unknown>) => request<Printer>('/api/printers', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input) }),
  updatePrinter: (id: string, input: Record<string, unknown>) => request<Printer>(`/api/printers/${id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input) }),
  archivePrinter: (id: string) => request<void>(`/api/printers/${id}`, { method: 'DELETE' }),
  refresh: (id?: string) => request<{ status: string }>(id ? `/api/printers/${id}/refresh` : '/api/refresh', { method: 'POST' }),
  replacements: (id: string) => request<{ items: Replacement[] }>(`/api/printers/${id}/replacements`),
  confirmCandidate: (id: string) => request<Replacement>(`/api/replacement-candidates/${id}/confirm`, { method: 'POST' }),
  dismissCandidate: (id: string) => request<Candidate>(`/api/replacement-candidates/${id}/dismiss`, { method: 'POST' }),
  addReplacement: (id: string, input: Record<string, unknown>) => request<Replacement>(`/api/printers/${id}/replacements`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input) }),
  getSettings: () => request<Settings>('/api/settings'),
  saveSettings: (input: Record<string, unknown>) => request<Settings>('/api/settings', { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input) }),
  testNotification: () => request<{ status: string }>('/api/notifications/test', { method: 'POST' }),
};
