import { useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState, type ReactNode, type Ref } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Volume2, X } from 'lucide-react';
import { Toast } from 'radix-ui';
import { api, type CriticalAlert } from '@/api';
import { Button } from '@/components/ui/button';
import { NotificationHistory, useNotificationHistory } from '@/components/NotificationHistory';
import chimeUrl from '@/assets/printer-alert.mp3?url';

const toastDuration = 8_000;
const maxVisibleToasts = 3;

type ToastAlert = Omit<CriticalAlert, 'category'> & { category: CriticalAlert['category'] | 'test' };

export type CriticalAlertToastControls = { preview: () => void };

const titles: Record<NonNullable<ToastAlert['category']>, string> = {
  paper_stop: 'Paper stop',
  supply_empty: 'Empty toner or ink',
  system_failure: 'Printer failure',
  supply_low: 'Low toner or ink',
  test: 'Test printer alert',
};

function alertKey(alert: ToastAlert) {
  return `${alert.id}:${alert.notification_type ?? alert.category}`;
}

function alertTitle(alert: ToastAlert) {
  return alert.category ? titles[alert.category] : 'Printer alert';
}

const emptyPreferences: Record<string, boolean> = {};

export function CriticalAlertToasts({ ref, announcerContainer, children }: {
  ref: Ref<CriticalAlertToastControls>;
  announcerContainer?: HTMLElement;
  children: ReactNode;
}) {
  const previousAlerts = useRef<Set<string> | null>(null);
  const previousVisible = useRef(new Set<string>());
  const audio = useRef<HTMLAudioElement>(null);
  const previewCount = useRef(0);
  const [queue, setQueue] = useState<CriticalAlert[]>([]);
  const [preview, setPreview] = useState<ToastAlert | null>(null);
  const [paused, setPaused] = useState(false);
  const [soundBlocked, setSoundBlocked] = useState(false);
  const { history, record, dismissWarning, markRead } = useNotificationHistory();
  const { data } = useQuery({
    queryKey: ['critical-alerts'],
    queryFn: api.listCriticalAlerts,
    refetchInterval: 5_000,
    refetchIntervalInBackground: true,
  });
  const preferences = data?.toast_notification_overrides ?? emptyPreferences;
  const enabled = useCallback((alert: CriticalAlert) =>
    (alert.notification_type && preferences[alert.notification_type] !== undefined
      ? preferences[alert.notification_type]
      : alert.toast_enabled) ?? true,
  [preferences]);

  useEffect(() => {
    if (!data) return;
    const previous = previousAlerts.current;
    previousAlerts.current = new Set(data.items.map(alertKey));
    if (!previous) return;
    const added = data.items.filter(alert => enabled(alert) && !previous.has(alertKey(alert)));
    setQueue(current => {
      const retained = current.filter(enabled);
      if (!added.length) return retained.length === current.length ? current : retained;
      const queued = new Set(retained.map(alertKey));
      return [...retained, ...added.filter(alert => !queued.has(alertKey(alert)))];
    });
  }, [data, enabled]);

  const playChime = useCallback(() => {
    const player = audio.current;
    if (!player?.paused) return;
    void player.play().then(
      () => setSoundBlocked(false),
      (error: unknown) => {
        if (error instanceof DOMException && error.name === 'NotAllowedError') {
          setSoundBlocked(true);
        }
      },
    );
  }, []);

  useImperativeHandle(ref, () => ({
    preview() {
      previewCount.current += 1;
      setPreview({
        id: String(previewCount.current),
        category: 'test',
        printer_name: 'Sample printer',
        message: 'This is a test of the dashboard alert.',
      });
      playChime();
    },
  }), [playChime]);

  const visibleAlerts = useMemo(() => queue.filter(enabled).slice(0, maxVisibleToasts), [queue, enabled]);
  useEffect(() => {
    const added = visibleAlerts.filter(alert => !previousVisible.current.has(alertKey(alert)));
    previousVisible.current = new Set(visibleAlerts.map(alertKey));
    if (!added.length) return;
    record(added.map(alert => ({
      key: alertKey(alert),
      title: alertTitle(alert),
      printer: alert.printer_name,
      message: alert.message,
    })));
    playChime();
  }, [visibleAlerts, record, playChime]);

  function dismiss(alert: ToastAlert) {
    if (alert.category === 'test') {
      setPreview(null);
      return;
    }
    setQueue(current => current.filter(item => item !== alert));
  }

  const visible: ToastAlert[] = preview ? [...visibleAlerts, preview] : visibleAlerts;

  return (
    <Toast.Provider duration={toastDuration} label="Printer alert" announcerContainer={announcerContainer}>
      <audio ref={audio} src={chimeUrl} preload="none" />
      <div className="topbar-actions">
        {soundBlocked && (
          <Button
            variant="ghost"
            size="icon"
            className="settings-button"
            aria-label="Enable alert sound"
            title="Enable alert sound"
            onClick={playChime}
          >
            <Volume2 size={18} aria-hidden="true" />
          </Button>
        )}
        {children}
        <NotificationHistory history={history} onDismiss={dismissWarning} onRead={markRead} />
      </div>
      {visible.map(alert => (
        <Toast.Root
          key={alertKey(alert)}
          className="printer-toast"
          type="background"
          onOpenChange={open => { if (!open) dismiss(alert); }}
          onEscapeKeyDown={event => {
            if (event.target instanceof Element && event.target.closest('.notification-history')) {
              event.preventDefault();
            }
          }}
          onPause={() => setPaused(true)}
          onResume={() => setPaused(false)}
        >
          <div
            className="printer-toast-progress"
            aria-hidden="true"
            style={{ animationDuration: `${toastDuration}ms`, animationPlayState: paused ? 'paused' : 'running' }}
          />
          <div className="printer-toast-copy">
            <Toast.Title className="printer-toast-title">{alertTitle(alert)}</Toast.Title>
            <Toast.Description className="printer-toast-description">
              <strong>{alert.printer_name}</strong>
              <span>{alert.message}</span>
            </Toast.Description>
          </div>
          <Toast.Close asChild>
            <Button variant="ghost" size="icon-sm" className="printer-toast-close" aria-label={`Dismiss ${alertTitle(alert)} alert for ${alert.printer_name}`}>
              <X size={15} aria-hidden="true" />
            </Button>
          </Toast.Close>
        </Toast.Root>
      ))}
      <Toast.Viewport className="printer-toast-viewport" label="Printer alerts ({hotkey})" />
    </Toast.Provider>
  );
}
