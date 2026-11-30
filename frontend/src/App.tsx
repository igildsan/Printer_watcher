import { Fragment, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Check, ChevronDown, Clock3, ExternalLink, Filter, LoaderCircle, Plus, Printer as PrinterIcon, RefreshCw, Search, Settings2, X } from 'lucide-react';
import { api, type Candidate, type CriticalAlertFeed, type LoggedInUser, type Printer, type Supply } from './api';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { CriticalAlertToasts, type CriticalAlertToastControls } from '@/components/CriticalAlertToasts';
import { NotificationPreferences, type NotificationChoices } from '@/components/NotificationPreferences';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { NativeSelect } from '@/components/ui/native-select';
import { Table, TableBody, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';

const detailTabs = {
  status: 'Status',
  supplies: 'Toner & supplies',
  replacements: 'Replacement history',
  history: 'Alert history',
  'user-log': 'User Log',
  edit: 'Edit',
} as const;
type Tab = keyof typeof detailTabs;
type Dialog = 'add' | 'settings' | null;
type SortKey = 'name' | 'address' | 'model' | 'system_status' | 'activity' | 'current_issue' | 'min_toner' | 'last_seen';

const SORT_KEY_ALIASES: Record<string, SortKey> = {
  name: 'name',
  address: 'address',
  model: 'model',
  system_status: 'system_status',
  activity: 'activity',
  current_issue: 'current_issue',
  min_toner: 'min_toner',
  last_seen: 'last_seen',
  status: 'system_status',
  last_poll_at: 'last_seen',
};

function sortKeyFromUrl(value: string | null): SortKey | null {
  return value ? SORT_KEY_ALIASES[value] ?? null : null;
}

const emptyForm = { name: '', address: '', location: '', model: '', collection_mode: 'auto', web_adapter: '', community: '' };
const SUPPLY_COLOR_RULES = [
  { pattern: /\b(?:black|sort)\b/i, color: 'black' },
  { pattern: /\bcyan\b/i, color: 'cyan' },
  { pattern: /\bmagenta\b/i, color: 'magenta' },
  { pattern: /\b(?:yellow|gul)\b/i, color: 'yellow' },
] as const;
type SupplyColor = typeof SUPPLY_COLOR_RULES[number]['color'] | 'other';

function supplyColor(supply: Supply): SupplyColor {
  const colorFromName = SUPPLY_COLOR_RULES.find(rule => rule.pattern.test(supply.name))?.color;
  if (colorFromName) return colorFromName;
  return SUPPLY_COLOR_RULES.some(rule => rule.color === supply.color) ? supply.color as SupplyColor : 'other';
}

function formatTime(value?: string | null) {
  if (!value) return 'Never';
  return new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Copenhagen', dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value));
}

function loggedInUserLabel(user?: LoggedInUser) {
  if (user?.status === 'signed_in' && user.username) return user.username;
  return user?.status === 'signed_out' ? 'No one signed in' : 'Unavailable';
}

function PrinterUserLog({ printer }: { printer: Printer }) {
  const [page, setPage] = useState(1);
  const history = useQuery({
    queryKey: ['printer-user-log', printer.id, page],
    queryFn: () => api.userLog(printer.id, page),
    refetchInterval: 5000,
  });
  const current = printer.logged_in_user;
  return <div className="user-log">
    <div className="subsection-heading"><div>
      <h3>Logged-in user</h3>
      <p>{loggedInUserLabel(current)}</p>
    </div>{current?.observed_at && <time dateTime={current.observed_at}>Observed at {formatTime(current.observed_at)}</time>}</div>
    <h3>Recent sign-ins and sign-outs</h3>
    {history.isPending ? <div className="subtle-loading" role="status"><LoaderCircle className="spin" size={16} /> Loading user log…</div>
      : history.isError ? <div className="user-log-actions">
        <p role="alert">Could not load the user log.</p>
        <Button variant="outline" size="sm" onClick={() => void history.refetch()}>Retry</Button>
      </div>
      : history.data.items.length > 0 ? <Table aria-label="Observed user events">
        <TableHeader><TableRow>
          <TableHead scope="col">User</TableHead><TableHead scope="col">Event</TableHead><TableHead scope="col">Observed at</TableHead>
        </TableRow></TableHeader>
        <TableBody>{history.data.items.map(item => <TableRow key={item.id}>
          <td>{item.username}</td>
          <td>{item.event === 'sign_in' ? 'Signed in' : 'Signed out'}</td>
          <td><time dateTime={item.observed_at}>{formatTime(item.observed_at)}</time></td>
        </TableRow>)}</TableBody>
      </Table> : <p className="history-empty">No user events recorded on this page.</p>}
    {history.data && (page > 1 || history.data.total > page * history.data.page_size) && <div className="user-log-actions" role="navigation" aria-label="User log pages">
      <Button variant="outline" size="sm" disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</Button>
      <span>Page {page}</span>
      <Button variant="outline" size="sm" disabled={history.data.total <= page * history.data.page_size} onClick={() => setPage(page + 1)}>Next</Button>
    </div>}
  </div>;
}

function statusLabel(printer: Printer) {
  const observation = printer.current_observation;
  if (observation.communication_status === 'unreachable') return 'Offline';
  const state = observation.operational_status ?? 'unknown';
  return ({ ready: 'Ready', sleeping: 'Sleeping', printing: 'Printing', warning: 'Warning', error: 'Error', unknown: 'Waiting for data' } as Record<string, string>)[state] ?? state;
}

function systemStatus(printer: Printer) {
  const observation = printer.current_observation;
  if (observation.communication_status === 'unreachable') return 'unreachable';
  return observation.components?.system ?? observation.components?.printer ?? observation.operational_status ?? 'unknown';
}

function systemStatusLabel(state: string) {
  return ({ ready: 'Ready', sleeping: 'Sleeping', printing: 'Printing', warning: 'Warning', error: 'Error', critical: 'Critical', unknown: 'Waiting for data', unreachable: 'Offline' } as Record<string, string>)[state] ?? state;
}

function activityLabel(activity?: string | null) {
  return ({ idle: 'Idle', printing: 'Printing', sleeping: 'Sleeping', warming_up: 'Warming up' } as Record<string, string>)[activity ?? ''] ?? '—';
}

function systemStatusTone(state: string, stale: boolean) {
  if (state === 'unreachable' || state === 'error' || state === 'critical') return 'danger';
  if (stale || state === 'warning') return 'warning';
  if (state === 'ready' || state === 'sleeping' || state === 'printing') return 'success';
  return 'neutral';
}

function alertTone(severity: string) {
  const tone = severity.toLowerCase();
  return ['critical', 'error', 'warning'].includes(tone) ? tone : 'info';
}

function toneFor(printer: Printer) {
  if (printer.status === 'unreachable' || printer.status === 'error') return 'danger';
  if (printer.active_alert_count || printer.low_toner || printer.status === 'warning' || printer.status === 'degraded' || printer.stale) return 'warning';
  if (printer.status === 'ready' || printer.status === 'sleeping') return 'success';
  return 'neutral';
}

function Meter({ supply, threshold }: { supply: Supply; threshold: number }) {
  const pct = supply.percent;
  const known = typeof pct === 'number';
  const tone = !known ? 'unknown' : pct <= 5 ? 'danger' : pct <= threshold ? 'warning' : 'good';
  const color = supplyColor(supply);
  return <div className="meter-row">
    <div className="meter-label"><span className={`color-swatch ${color}`} aria-hidden="true" /><span>{supply.name}</span></div>
    <div className="meter-track" role="meter" aria-label={`${supply.name} level`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={known ? pct : undefined} aria-valuetext={known ? `${pct}% remaining` : 'Unknown'}>
      {known && <span className={`meter-fill ${tone}`} style={{ width: `${pct}%` }} />}
      {!known && <span className="meter-unknown" />}
    </div>
    <span className={`meter-value ${tone}`}>{known ? `${pct}%` : 'Unknown'}</span>
  </div>;
}

function SortableTableHead({
  label,
  column,
  activeColumn,
  order,
  onSort,
}: {
  label: string;
  column: SortKey;
  activeColumn: SortKey;
  order: 'asc' | 'desc';
  onSort: (column: SortKey) => void;
}) {
  const active = activeColumn === column;
  const direction = active && order === 'asc' ? 'desc' : 'asc';
  const directionLabel = direction === 'asc' ? 'ascending' : 'descending';

  return <TableHead aria-sort={active ? order === 'asc' ? 'ascending' : 'descending' : undefined}>
    <Button
      variant="ghost"
      size="sm"
      className={`sort-heading${active ? ` active ${order}` : ''}`}
      aria-label={`Sort by ${label}${active ? `, currently ${order === 'asc' ? 'ascending' : 'descending'}` : ''}. Click to sort ${directionLabel}.`}
      onClick={() => onSort(column)}
    >
      {label}{active && <ChevronDown size={12} aria-hidden="true" />}
    </Button>
  </TableHead>;
}

function App() {
  const queryClient = useQueryClient();
  const params = new URLSearchParams(window.location.search);
  const requestedSort = sortKeyFromUrl(params.get('sort'));
  const initialSortBy = requestedSort ?? 'name';
  const [search, setSearch] = useState(params.get('q') ?? '');
  const [attention, setAttention] = useState(params.get('attention') === '1');
  const [selectedId, setSelectedId] = useState(params.get('printer') ?? '');
  const [sortBy, setSortBy] = useState<SortKey>(initialSortBy);
  const [sortOrder, setSortOrder] = useState<'asc' | 'desc'>(
    requestedSort && params.get('sort_order')?.toLowerCase() === 'desc' ? 'desc' : 'asc',
  );
  const [dialog, setDialog] = useState<Dialog>(null);
  const [detailTab, setDetailTab] = useState<Tab>('status');
  const [form, setForm] = useState(emptyForm);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const searchInputRef = useRef<HTMLInputElement>(null);
  const dialogTriggerRef = useRef<HTMLElement | null>(null);
  const criticalAlertToastsRef = useRef<CriticalAlertToastControls>(null);
  const [alertAnnouncer, setAlertAnnouncer] = useState<HTMLDivElement | null>(null);

  const queryString = useMemo(() => new URLSearchParams({ search, attention_needed: String(attention), sort_by: sortBy, sort_order: sortOrder }).toString(), [search, attention, sortBy, sortOrder]);
  const printersQuery = useQuery({ queryKey: ['printers', queryString], queryFn: () => api.listPrinters(new URLSearchParams(queryString)), placeholderData: previousData => previousData, refetchInterval: 5000 });
  const printers = printersQuery.data?.items ?? [];
  const selected = printers.find(item => item.id === selectedId);
  const detailQuery = useQuery({ queryKey: ['printer', selected?.id], queryFn: () => api.getPrinter(selected!.id), enabled: Boolean(selected?.id), refetchInterval: 5000 });
  const replacementsQuery = useQuery({ queryKey: ['replacements', selected?.id], queryFn: () => api.replacements(selected!.id), enabled: Boolean(selected?.id) && detailTab === 'replacements' });
  const settingsQuery = useQuery({ queryKey: ['settings'], queryFn: api.getSettings });
  const [notificationChoices, setNotificationChoices] = useState<NotificationChoices>({});
  const [savingSettings, setSavingSettings] = useState(false);

  function refresh() {
    setMessage('Refresh queued');
    api.refresh(selected?.id).then(() => {
      void queryClient.invalidateQueries({ queryKey: ['printer-user-log'] });
      return queryClient.invalidateQueries({ queryKey: ['printers'] });
    }).catch(reason => setError(reason.message));
  }

  const addMutation = useMutation({ mutationFn: api.addPrinter, onSuccess: printer => { setDialog(null); setForm(emptyForm); setSelectedId(printer.id); setDetailTab('status'); setMessage('Printer added. First poll started.'); queryClient.invalidateQueries({ queryKey: ['printers'] }); }, onError: reason => setError(reason.message) });
  const updateMutation = useMutation({ mutationFn: ({ id, input }: { id: string; input: Record<string, unknown> }) => api.updatePrinter(id, input), onSuccess: () => { setDetailTab('status'); setError(''); queryClient.invalidateQueries({ queryKey: ['printers'] }); setMessage('Printer updated'); }, onError: reason => setError(reason.message) });
  const candidateMutation = useMutation({ mutationFn: async ({ candidate, confirm }: { candidate: Candidate; confirm: boolean }) => { if (confirm) await api.confirmCandidate(candidate.id); else await api.dismissCandidate(candidate.id); }, onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['printer', selected?.id] }); queryClient.invalidateQueries({ queryKey: ['replacements', selected?.id] }); queryClient.invalidateQueries({ queryKey: ['printers'] }); }, onError: reason => setError(reason.message) });

  function selectPrinter(printer: Printer) {
    const nextSelectedId = selectedId === printer.id ? '' : printer.id;
    setSelectedId(nextSelectedId);
    if (detailTab === 'edit') setDetailTab('status');
    const next = new URLSearchParams(window.location.search);
    if (nextSelectedId) next.set('printer', nextSelectedId);
    else next.delete('printer');
    window.history.replaceState({}, '', `${window.location.pathname}?${next}`);
  }

  function openAdd(event: React.MouseEvent<HTMLButtonElement>) {
    dialogTriggerRef.current = event.currentTarget;
    setError('');
    setForm(emptyForm);
    setDialog('add');
  }
  function beginEdit() {
    if (!selected) return;
    setError('');
    setForm({ name: selected.name, address: selected.address, location: selected.location ?? '', model: selected.model ?? '', collection_mode: selected.collection_mode, web_adapter: selected.web_adapter ?? '', community: '' });
    setDetailTab('edit');
  }

  function submitEdit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected) return;
    const input = { ...form, web_adapter: form.web_adapter || null, community: form.community || undefined };
    updateMutation.mutate({ id: selected.id, input });
  }

  const lowTonerThreshold = settingsQuery.data?.low_toner_threshold ?? 20;
  const supplies = selected?.current_observation.supplies ?? [];
  const tonerSupplies = supplies.filter(supply => supply.kind === 'toner' || supply.kind === 'ink');
  const wasteContainerSupplies = supplies.filter(supply => supply.kind === 'waste_container');
  const otherSupplies = supplies.filter(supply => supply.kind !== 'toner' && supply.kind !== 'ink' && supply.kind !== 'waste_container');
  const detail = detailQuery.data;
  const activeAlerts = detail?.alerts.filter(alert => !alert.resolved_at) ?? [];
  const candidates = detail?.replacement_candidates ?? [];

  function updateSort(column: SortKey) {
    const nextOrder = sortBy === column && sortOrder === 'asc' ? 'desc' : 'asc';
    setSortBy(column);
    setSortOrder(nextOrder);
    const next = new URLSearchParams(window.location.search);
    if (column === 'name' && nextOrder === 'asc') {
      next.delete('sort');
      next.delete('sort_order');
    } else {
      next.set('sort', column);
      next.set('sort_order', nextOrder);
    }
    const query = next.toString();
    window.history.replaceState({}, '', `${window.location.pathname}${query ? `?${query}` : ''}${window.location.hash}`);
  }

  function updateForm(key: keyof typeof emptyForm, value: string) { setForm(previous => ({ ...previous, [key]: value })); }

  function closeDialog() {
    setError('');
    setDialog(null);
  }

  async function saveSettings(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!settingsQuery.data || savingSettings) return;
    const data = new FormData(event.currentTarget);
    const input: Record<string, unknown> = { poll_interval_seconds: Number(data.get('poll_interval_seconds')), low_toner_threshold: Number(data.get('low_toner_threshold')) };
    input.notification_preferences = notificationChoices;
    const webhook = String(data.get('discord_webhook') ?? '').trim();
    if (webhook) input.discord_webhook = webhook;
    if (data.get('clear_discord_webhook') === 'on') input.clear_discord_webhook = true;
    setError('');
    setSavingSettings(true);
    try {
      const settings = await api.saveSettings(input);
      await queryClient.cancelQueries({ queryKey: ['critical-alerts'] });
      queryClient.setQueryData<CriticalAlertFeed>(['critical-alerts'], previous => previous && {
        ...previous,
        toast_notification_overrides: settings.toast_notification_overrides,
      });
      queryClient.setQueryData(['settings'], settings);
      void queryClient.invalidateQueries({ queryKey: ['critical-alerts'] });
      setMessage('Settings saved');
      setDialog(null);
    }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not save settings'); }
    finally { setSavingSettings(false); }
  }

  function saveManualReplacement(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected) return;
    const data = new FormData(event.currentTarget);
    const manual = data.get('supply_key') === '__manual';
    const form = event.currentTarget;
    api.addReplacement(selected.id, { supply_key: manual ? data.get('manual_supply_key') : data.get('supply_key'), supply_name: data.get('supply_name'), note: data.get('note') }).then(() => {
      queryClient.invalidateQueries({ queryKey: ['replacements', selected.id] });
      setMessage('Replacement recorded');
      form.reset();
    }).catch(reason => setError(reason.message));
  }

  function renderSelectedDetails() {
    if (!selected) return null;
    return <Card id={`printer-details-${selected.id}`} className="detail-panel p-0 gap-0" role="region" aria-label={`${selected.name} details`}>
      <Tabs className="detail-tabs gap-0" value={detailTab} onValueChange={value => { if (value === 'edit') beginEdit(); else setDetailTab(value as Tab); }}>
        <div className="detail-tabbar">
          <TabsList aria-label="Printer details">{(Object.keys(detailTabs) as Tab[]).map(tab => <TabsTrigger key={tab} value={tab}>{detailTabs[tab]}{tab === 'replacements' && candidates.length > 0 && <Badge variant="secondary" className="tab-count">{candidates.length}</Badge>}{tab === 'history' && (detail?.alerts.length ?? 0) > 0 && <Badge variant="secondary" className="tab-count">{detail?.alerts.length}</Badge>}</TabsTrigger>)}</TabsList>
        </div>
      <TabsContent value={detailTab} className="detail-content">
        {detailTab === 'user-log' ? <PrinterUserLog key={selected.id} printer={selected} /> : detailTab === 'edit' ? <PrinterEditForm form={form} onChange={updateForm} onSubmit={submitEdit} onCancel={() => { setError(''); setDetailTab('status'); }} error={error} isSaving={updateMutation.isPending} /> : detailQuery.isPending ? <div className="subtle-loading"><LoaderCircle className="spin" size={17} />Loading printer details…</div> : detailTab === 'status' ? (
          <div className="status-layout">
            <div className="status-list">
              <div className="status-row"><span className={`status-icon ${toneFor(selected)}`}><i /></span><span className="status-label">Overall</span><strong>{statusLabel(selected)}</strong></div>
              {Object.entries(selected.current_observation.components ?? { printer: selected.current_observation.operational_status ?? 'unknown' }).map(([component, value]) => <div className="status-row" key={component}><span className={`status-icon ${value === 'error' || value === 'critical' ? 'danger' : value === 'warning' ? 'warning' : 'success'}`}><i /></span><span className="status-label">{component}</span><strong className="status-description">{value}</strong></div>)}
            </div>
            <aside className="issues-panel" aria-labelledby="active-issues-heading">
              <div className="issues-heading"><h3 id="active-issues-heading">Active issues</h3><span className="issue-count">{activeAlerts.length}</span></div>
              {activeAlerts.length > 0 ? <div className="active-alerts">{activeAlerts.map(alert => <div className={`active-alert ${['critical', 'error', 'warning'].includes(alert.severity.toLowerCase()) ? alert.severity.toLowerCase() : 'info'}`} key={alert.id}><AlertTriangle size={16} aria-hidden="true" /><span className="active-alert-copy"><strong>{alert.severity}</strong><span>{alert.message}</span></span></div>)}</div> : <p className="empty-copy">No active errors, warnings, or critical alerts.</p>}
            </aside>
          </div>
        ) : detailTab === 'supplies' ? <div className="supplies-layout"><div><div className="subsection-heading"><h3>Toner & ink</h3><span>{tonerSupplies.length} supplies</span></div>{tonerSupplies.length ? tonerSupplies.map(item => <Meter key={item.key} supply={item} threshold={lowTonerThreshold} />) : <p className="empty-copy">No toner readings yet. Numeric levels remain unknown until a printer reports them.</p>}</div><div className="other-supplies">{wasteContainerSupplies.length > 0 && <div className="waste-capacity"><div className="subsection-heading"><h3>Waste container capacity</h3><span>{wasteContainerSupplies.length} supplies</span></div><p className="empty-copy">Percentage shows remaining space; 0% means full.</p>{wasteContainerSupplies.map(item => <Meter key={item.key} supply={item} threshold={lowTonerThreshold} />)}</div>}<div className="subsection-heading"><h3>Other components</h3><span>{otherSupplies.length}</span></div>{otherSupplies.length ? otherSupplies.map(item => <div className="component-supply" key={item.key}><span>{item.name}</span><span className="component-state">{typeof item.percent === 'number' ? `${item.percent}%` : item.state ?? 'Status reported'}</span></div>) : <p className="empty-copy">No other monitored components.</p>}</div></div> : detailTab === 'replacements' ? <div className="replacement-layout"><div className="subsection-heading"><div><h3>Replacement history</h3><p>Confirm suggestions before they become part of the record.</p></div><Button variant="outline" size="sm" onClick={() => setMessage('Select a toner supply to record a replacement below.')}><Plus size={14} /> Record replacement</Button></div>{candidates.length > 0 && <div className="candidate-list"><h4>Suggested replacements</h4>{candidates.map(candidate => <CandidateRow key={candidate.id} candidate={candidate} onConfirm={() => candidateMutation.mutate({ candidate, confirm: true })} onDismiss={() => candidateMutation.mutate({ candidate, confirm: false })} />)}</div>}<ReplacementForm supplies={tonerSupplies} onSubmit={saveManualReplacement} />{replacementsQuery.isPending ? <div className="subtle-loading"><LoaderCircle className="spin" size={16} />Loading history…</div> : replacementsQuery.data?.items.length ? <div className="history-list">{replacementsQuery.data.items.map(item => <div className="history-row" key={item.id}><span className="history-check"><Check size={14} /></span><span><strong>{item.supply_name}</strong><small>{item.note || 'Replacement confirmed'}</small></span><time>{formatTime(item.replaced_at)}</time></div>)}</div> : <div className="history-empty">No confirmed replacements recorded yet.</div>}</div> : <div className="alert-history-list" aria-label="Alert history">{detail?.alerts.length ? detail.alerts.map(alert => { const resolved = Boolean(alert.resolved_at); const tone = alertTone(alert.severity); return <article className={`alert-history-entry ${tone}`} key={alert.id}><span className="alert-history-icon"><AlertTriangle size={15} aria-hidden="true" /></span><div className="alert-history-content"><div className="alert-history-title"><span className={`alert-history-severity ${tone}`}>{alert.severity}</span><strong>{alert.message}</strong></div><div className="alert-history-meta"><span className={`alert-history-state ${resolved ? 'resolved' : 'active'}`}>{resolved ? 'Resolved' : 'Active'}</span><time dateTime={alert.opened_at}>Opened {formatTime(alert.opened_at)}</time><time dateTime={alert.last_seen_at}>Last seen {formatTime(alert.last_seen_at)}</time>{alert.resolved_at && <time dateTime={alert.resolved_at}>Resolved {formatTime(alert.resolved_at)}</time>}</div></div></article>; }) : <p className="alert-history-empty">No alert history has been recorded for this printer yet.</p>}</div>}
      </TabsContent>
      </Tabs>
    </Card>;
  }

  return <main className="app-shell">
    <header className="topbar">
      <a className="brand" href="/" aria-label="Printer Watcher home"><span className="brand-mark"><PrinterIcon size={19} /></span><h1 className="brand-title">Printer <span className="brand-light">Watcher</span></h1></a>
      <div className="topbar-meta">
        <span className="live-indicator"><i /> Local monitor</span>
        <span className="top-separator" />
        <span className="updated-label"><Clock3 size={14} /> Updated {formatTime(printers.reduce<string | null>((latest, item) => !latest || (item.last_poll_at && item.last_poll_at > latest) ? item.last_poll_at ?? latest : latest, null))}</span>
        <div>
          <CriticalAlertToasts ref={criticalAlertToastsRef} announcerContainer={alertAnnouncer ?? undefined}>
            <Button variant="ghost" size="icon" className="settings-button" aria-label="Settings" onClick={event => { dialogTriggerRef.current = event.currentTarget; setError(''); setNotificationChoices({}); void settingsQuery.refetch(); setDialog('settings'); }}><Settings2 size={18} /></Button>
          </CriticalAlertToasts>
        </div>
      </div>
    </header>

    {(message || error || printersQuery.isError) && <Alert className={`notice ${error || printersQuery.isError ? 'notice-error' : 'notice-success'}`} variant={error || printersQuery.isError ? 'destructive' : 'default'} role={error || printersQuery.isError ? 'alert' : 'status'}><AlertDescription>{error || (printersQuery.isError ? 'Could not load printers. Check the local server.' : message)}</AlertDescription><Button variant="ghost" size="icon-sm" aria-label="Dismiss message" onClick={() => { setMessage(''); setError(''); }}><X size={15} /></Button></Alert>}

    <Card className="fleet-panel p-0 gap-0" role="region" aria-label="Printer fleet">
      <div className="panel-toolbar">
        <div className="search-box"><Search size={16} /><Input ref={searchInputRef} aria-label="Search printers" placeholder="Search by name, model, or address" value={search} onChange={event => setSearch(event.target.value)} /></div>
        <Button variant="outline" size="sm" className={attention ? 'filter-button active' : 'filter-button'} onClick={() => setAttention(value => !value)} aria-pressed={attention}><Filter size={15} /> Needs attention{attention && <Check size={14} />}</Button>
        <div className="toolbar-spacer" />
        <div className="toolbar-actions">
          <Button variant="outline" size="sm" aria-label="Refresh printers" onClick={refresh}><RefreshCw size={15} /><span className="toolbar-action-label">Refresh</span></Button>
          <Button size="sm" aria-label="Add printer" onClick={openAdd}><Plus size={16} /><span className="toolbar-action-label">Add printer</span></Button>
        </div>
      </div>

      {printersQuery.isPending ? <div className="loading-state"><LoaderCircle className="spin" size={22} />Loading printers…</div> : printers.length === 0 ? <div className="empty-state"><div className="empty-icon"><PrinterIcon size={23} /></div><h2>{search || attention ? 'No printers match this view' : 'No printers added yet'}</h2><p>{search || attention ? 'Adjust the search or turn off the attention filter.' : 'Add a printer by IP address to start monitoring your fleet.'}</p>{!search && !attention && <Button onClick={openAdd}><Plus size={16} /> Add your first printer</Button>}</div> : <Table className="printer-table" containerClassName="table-scroll"><colgroup><col className="printer-col" /><col className="address-col" /><col className="model-col" /><col className="status-col" /><col className="activity-col" /><col className="logged-in-user-col" /><col className="issue-col" /><col className="supplies-col" /><col className="last-seen-col" /></colgroup><TableHeader><TableRow>
        <SortableTableHead label="Printer" column="name" activeColumn={sortBy} order={sortOrder} onSort={updateSort} />
        <SortableTableHead label="Address" column="address" activeColumn={sortBy} order={sortOrder} onSort={updateSort} />
        <SortableTableHead label="Model" column="model" activeColumn={sortBy} order={sortOrder} onSort={updateSort} />
        <SortableTableHead label="System status" column="system_status" activeColumn={sortBy} order={sortOrder} onSort={updateSort} />
        <SortableTableHead label="Activity" column="activity" activeColumn={sortBy} order={sortOrder} onSort={updateSort} />
        <TableHead scope="col">Logged-in user</TableHead>
        <SortableTableHead label="Current issue" column="current_issue" activeColumn={sortBy} order={sortOrder} onSort={updateSort} />
        <SortableTableHead label="Supplies" column="min_toner" activeColumn={sortBy} order={sortOrder} onSort={updateSort} />
        <SortableTableHead label="Last seen" column="last_seen" activeColumn={sortBy} order={sortOrder} onSort={updateSort} />
      </TableRow></TableHeader><TableBody>{printers.map(printer => {
        const printerSupplies = (printer.current_observation.supplies ?? []).filter(item => item.kind === 'toner' || item.kind === 'ink');
        const stateTone = toneFor(printer);
        const systemState = systemStatus(printer);
        const systemTone = systemStatusTone(systemState, printer.stale ?? false);
        const issue = printer.current_observation.last_error ?? ((printer.active_alert_count ?? 0) > 0 ? `${printer.active_alert_count} active issue${printer.active_alert_count === 1 ? '' : 's'}` : printer.low_toner ? 'Low toner' : '—');
        const isSelected = selected?.id === printer.id;
        const detailsId = `printer-details-${printer.id}`;
        return <Fragment key={printer.id}>
        <tr className={isSelected ? 'selected' : ''} onClick={() => selectPrinter(printer)} onKeyDown={event => { if (event.target === event.currentTarget && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); selectPrinter(printer); } }} tabIndex={0} aria-selected={isSelected} aria-expanded={isSelected} aria-controls={isSelected ? detailsId : undefined}>
          <td><div className="printer-name-cell"><span className={`printer-glyph ${stateTone}`}><PrinterIcon size={16} /></span><span><strong>{printer.name}</strong>{printer.location && <small>{printer.location}</small>}</span></div></td>
          <td><a className="address-link" href={`http://${printer.address}`} target="_blank" rel="noreferrer" onClick={event => event.stopPropagation()}>{printer.address}<ExternalLink size={12} /></a></td>
          <td className="model-cell" title={printer.model || 'Model not detected'}>{printer.model || 'Model not detected'}</td>
          <td><Badge variant={systemTone === 'danger' ? 'destructive' : systemTone === 'warning' ? 'secondary' : 'outline'} className={`state-pill ${systemTone}`}><i />{printer.stale ? 'Stale' : systemStatusLabel(systemState)}</Badge></td>
          <td><span className={`activity-value ${printer.activity ?? 'unknown'}`}>{activityLabel(printer.activity)}</span></td>
          <td className="logged-in-user-cell" title={loggedInUserLabel(printer.logged_in_user)}>{loggedInUserLabel(printer.logged_in_user)}</td>
          <td className={issue === '—' ? 'muted-cell' : stateTone === 'danger' ? 'issue-danger' : stateTone === 'warning' ? 'issue-warning' : 'muted-cell'}>{issue}</td>
          <td className="supplies-cell"><div className="mini-supplies" role="group" aria-label="Supply levels">{printerSupplies.length ? printerSupplies.map(supply => {
            const percent = typeof supply.percent === 'number' ? Math.min(100, Math.max(0, supply.percent)) : null;
            const color = supplyColor(supply);
            const low = percent !== null && percent <= lowTonerThreshold;
            const value = percent === null ? 'Unknown' : `${percent}% remaining`;
            return <span className="mini-supply" key={supply.key} title={`${supply.name}: ${value}`}>
              <span className={`mini-progress ${color} ${low ? 'low' : ''}`} role="meter" aria-label={`${supply.name} in printer list`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent ?? undefined} aria-valuetext={value}>
                {percent === null ? <span className="mini-progress-unknown" /> : <span className="mini-progress-fill" style={{ width: `${percent}%` }} />}
                <span className="mini-supply-value" aria-hidden="true">{percent === null ? '—' : `${percent}%`}</span>
              </span>
            </span>;
          }) : <span className="muted-cell">Unknown</span>}</div></td>
          <td className="last-seen">{formatTime(printer.current_observation.last_success_at)}</td>
        </tr>
        {isSelected && <tr className="expanded-detail-row"><td colSpan={9}>{renderSelectedDetails()}</td></tr>}
        </Fragment>;
        })}</TableBody></Table>}
    </Card>

    <footer className="footer"><span><span className="footer-dot" /> Data stored locally</span><span>Refresh interval 60 seconds</span></footer>

    <Dialog open={Boolean(dialog)} onOpenChange={open => { if (!open && !savingSettings) closeDialog(); }}>
      <DialogContent className="dialog sm:max-w-[510px] gap-0" showCloseButton={false} onOpenAutoFocus={event => { const initialFocus = (event.currentTarget as HTMLElement).querySelector<HTMLElement>('[data-dialog-autofocus]'); if (initialFocus) { event.preventDefault(); initialFocus.focus(); } }} onCloseAutoFocus={event => { event.preventDefault(); if (dialogTriggerRef.current?.isConnected) dialogTriggerRef.current.focus(); else searchInputRef.current?.focus(); }}>
        <DialogHeader className="dialog-heading"><div><span className="eyebrow">{dialog === 'settings' ? 'PREFERENCES' : 'NEW DEVICE'}</span><DialogTitle>{dialog === 'settings' ? 'Monitor settings' : 'Add printer'}</DialogTitle><DialogDescription className="sr-only">{dialog === 'settings' ? 'Configure polling and notifications.' : 'Add a printer to the local monitor.'}</DialogDescription></div>{dialog === 'add' && <DialogClose asChild><Button variant="ghost" size="icon" aria-label="Close dialog"><X size={18} /></Button></DialogClose>}</DialogHeader>
        {error && <div className="form-error" role="alert">{error}</div>}
        {dialog === 'add' && <form className="form-stack" onSubmit={event => { event.preventDefault(); const input = { ...form, web_adapter: form.web_adapter || null, community: form.community || undefined }; addMutation.mutate(input); }}>
          <Label>Display name<Input data-dialog-autofocus required maxLength={120} value={form.name} onChange={event => updateForm('name', event.target.value)} placeholder="e.g. Office copier" /></Label>
          <Label>Printer IP address<Input required inputMode="decimal" value={form.address} onChange={event => updateForm('address', event.target.value)} placeholder="192.168.1.25" /></Label>
          <div className="form-grid"><Label>Location<Input value={form.location} onChange={event => updateForm('location', event.target.value)} placeholder="Optional" /></Label><Label>Model<Input value={form.model} onChange={event => updateForm('model', event.target.value)} placeholder="Detected automatically" /></Label></div>
          <div className="form-grid"><Label>Collection mode<NativeSelect className="w-full" value={form.collection_mode} onChange={event => updateForm('collection_mode', event.target.value)}><option value="auto">Automatic (SNMP, then web)</option><option value="snmp_only">SNMP only</option><option value="web_only">Web status only</option></NativeSelect></Label><Label>Web adapter<NativeSelect className="w-full" value={form.web_adapter} onChange={event => updateForm('web_adapter', event.target.value)}><option value="">Detect automatically</option><option value="hp_p2055">HP LaserJet P2055</option><option value="km_4422">Konica Minolta bizhub 4422</option><option value="km_758">Konica Minolta bizhub 758</option><option value="ricoh_im_c4510">Ricoh IM C4510</option></NativeSelect></Label></div>
          <Label>SNMP community<Input type="password" autoComplete="new-password" value={form.community} onChange={event => updateForm('community', event.target.value)} placeholder="Optional; defaults to public" /></Label>
          <p className="form-hint">Only IPv4 addresses in configured printer networks are accepted. Community strings are encrypted before storage.</p>
          <div className="dialog-actions"><Button type="button" variant="outline" onClick={closeDialog}>Cancel</Button><Button type="submit" disabled={addMutation.isPending}>{addMutation.isPending && <LoaderCircle className="spin" size={15} />}Add printer</Button></div>
        </form>}
        {dialog === 'settings' && <div ref={setAlertAnnouncer} />}
        {dialog === 'settings' && settingsQuery.isPending && <p className="form-hint">Loading monitor settings…</p>}
        {dialog === 'settings' && settingsQuery.isError && !settingsQuery.data && <div className="form-error" role="alert">Could not load monitor settings. <Button type="button" variant="link" size="sm" onClick={() => settingsQuery.refetch()}>Retry</Button></div>}
        {dialog === 'settings' && settingsQuery.data && <form className="form-stack" onSubmit={saveSettings}>
          <Label>Poll interval, seconds<Input data-dialog-autofocus name="poll_interval_seconds" type="number" min="30" max="3600" defaultValue={settingsQuery.data.poll_interval_seconds ?? 60} /></Label>
          <Label>Low toner warning threshold, percent<Input name="low_toner_threshold" type="number" min="1" max="50" defaultValue={settingsQuery.data.low_toner_threshold ?? 20} /></Label>
          <Label>Discord webhook URL<Input name="discord_webhook" type="password" autoComplete="new-password" placeholder={settingsQuery.data.discord_configured ? 'Saved securely; enter a new URL to replace' : 'https://discord.com/api/webhooks/…'} /></Label>
          {settingsQuery.data.discord_configured && <div className="checkbox-option"><Checkbox id="clear-discord-webhook" name="clear_discord_webhook" value="on" aria-label="Clear saved webhook" /><Label htmlFor="clear-discord-webhook">Clear saved webhook</Label></div>}
          <NotificationPreferences types={settingsQuery.data.notification_types} choices={notificationChoices} onToggle={(channel, type, checked) => {
            setNotificationChoices(previous => {
              const changes = { ...previous[channel] };
              if (checked === type[channel]) delete changes[type.key];
              else changes[type.key] = checked;
              return { ...previous, [channel]: changes };
            });
          }} />
          <p className="form-hint">A dash uses the monitor’s default. Printer-specific alert types appear after detection. Test messages and toasts work independently of these settings.</p>
          <div className="dialog-actions settings-actions">
            <div>
              <Button type="button" variant="outline" size="sm" onClick={() => api.testNotification().then(() => setMessage('Discord test message queued')).catch(reason => setError(reason.message))}>Send test message</Button>
              <Button type="button" variant="outline" size="sm" onClick={() => criticalAlertToastsRef.current?.preview()}>Test alert toast</Button>
            </div>
            <div>
              <Button type="button" variant="outline" onClick={closeDialog} disabled={savingSettings}>Cancel</Button>
              <Button type="submit" disabled={savingSettings}>Save settings</Button>
            </div>
          </div>
        </form>}
      </DialogContent>
    </Dialog>

  </main>;
}

function PrinterEditForm({
  form,
  onChange,
  onSubmit,
  onCancel,
  error,
  isSaving,
}: {
  form: typeof emptyForm;
  onChange: (key: keyof typeof emptyForm, value: string) => void;
  onSubmit: (event: React.FormEvent<HTMLFormElement>) => void;
  onCancel: () => void;
  error: string;
  isSaving: boolean;
}) {
  return <form className="detail-edit-form" onSubmit={onSubmit}>
    {error && <div className="form-error" role="alert">{error}</div>}
    <div className="detail-edit-grid">
      <fieldset className="form-stack">
        <legend>Printer details</legend>
        <Label>Display name
          <Input required maxLength={120} value={form.name} onChange={event => onChange('name', event.target.value)} />
        </Label>
        <Label>Location
          <Input value={form.location} onChange={event => onChange('location', event.target.value)} placeholder="Optional" />
        </Label>
        <Label>Model
          <Input value={form.model} onChange={event => onChange('model', event.target.value)} placeholder="Detected automatically" />
        </Label>
      </fieldset>
      <fieldset className="form-stack">
        <legend>Connection settings</legend>
        <Label>Printer IP address
          <Input required inputMode="decimal" aria-describedby="edit-address-hint" value={form.address} onChange={event => onChange('address', event.target.value)} />
        </Label>
        <p id="edit-address-hint" className="edit-field-hint">Use an IPv4 address in a configured printer network.</p>
        <div className="form-grid">
          <Label>Collection mode
            <NativeSelect value={form.collection_mode} onChange={event => onChange('collection_mode', event.target.value)}>
              <option value="auto">Automatic (SNMP, then web)</option>
              <option value="snmp_only">SNMP only</option>
              <option value="web_only">Web status only</option>
            </NativeSelect>
          </Label>
          <Label>Web adapter
            <NativeSelect value={form.web_adapter} onChange={event => onChange('web_adapter', event.target.value)}>
              <option value="">Detect automatically</option>
              <option value="hp_p2055">HP LaserJet P2055</option>
              <option value="km_4422">Konica Minolta bizhub 4422</option>
              <option value="km_758">Konica Minolta bizhub 758</option>
              <option value="ricoh_im_c4510">Ricoh IM C4510</option>
            </NativeSelect>
          </Label>
        </div>
        <Label>SNMP community
          <Input type="password" autoComplete="new-password" aria-describedby="edit-community-hint" value={form.community} onChange={event => onChange('community', event.target.value)} />
        </Label>
        <p id="edit-community-hint" className="edit-field-hint">Leave blank to keep the current value.</p>
      </fieldset>
    </div>
    <div className="detail-edit-actions">
      <Button type="button" variant="outline" onClick={onCancel}>Cancel</Button>
      <Button type="submit" disabled={isSaving}>
        {isSaving && <LoaderCircle className="spin" size={15} />}
        Save changes
      </Button>
    </div>
  </form>;
}

function CandidateRow({ candidate, onConfirm, onDismiss }: { candidate: Candidate; onConfirm: () => void; onDismiss: () => void }) {
  const evidence = candidate.evidence;
  const reason = evidence.current_serial && evidence.previous_serial ? 'Cartridge identifier changed' : `Toner rose from ${evidence.previous_percent ?? 'unknown'}% to ${evidence.current_percent ?? 'unknown'}%`;
  return <div className="candidate-row"><span className="candidate-mark"><AlertTriangle size={15} /></span><span className="candidate-copy"><strong>{String(evidence.supply_name ?? 'Supply replacement')}</strong><small>{reason} · {formatTime(candidate.created_at)}</small></span><Button variant="ghost" size="sm" onClick={onDismiss}>Dismiss</Button><Button size="sm" onClick={onConfirm}><Check size={14} /> Confirm</Button></div>;
}

function ReplacementForm({ supplies, onSubmit }: { supplies: Supply[]; onSubmit: (event: React.FormEvent<HTMLFormElement>) => void }) {
  const [manualSupply, setManualSupply] = useState('');
  const selectedSupply = supplies.find(item => item.key === manualSupply);
  return <form className="manual-replacement" onSubmit={event => { onSubmit(event); setManualSupply(''); }}><Label>Supply<NativeSelect className="w-full" required name="supply_key" value={manualSupply} onChange={event => setManualSupply(event.target.value)}><option value="">Choose a toner supply</option>{supplies.map(item => <option key={item.key} value={item.key}>{item.name}</option>)}<option value="__manual">Enter supply manually</option></NativeSelect></Label>{manualSupply === '__manual' ? <><Label>Supply key<Input required name="manual_supply_key" placeholder="toner:black" /></Label><Label>Name<Input required name="supply_name" maxLength={255} placeholder="Black toner" /></Label></> : <input type="hidden" name="supply_name" value={selectedSupply?.name ?? ''} />}<Label>Note<Input name="note" maxLength={500} placeholder="Optional details" /></Label><Button variant="outline" size="sm" type="submit" disabled={!selectedSupply && manualSupply !== '__manual'}><Plus size={14} /> Record</Button></form>;
}

export default App;
