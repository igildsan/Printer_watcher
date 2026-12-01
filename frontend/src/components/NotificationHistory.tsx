import { useCallback, useEffect, useRef, useState } from 'react';
import { Bell, X } from 'lucide-react';
import { Popover } from 'radix-ui';
import { Button } from '@/components/ui/button';

const storageKey = 'printer-watcher:notification-history:v1';
const historyLimit = 10;
const timeFormat = new Intl.DateTimeFormat('en-GB', { dateStyle: 'medium', timeStyle: 'short' });

type Warning = { key: string; title: string; printer: string; message: string };
type HistoryEntry = Warning & { shownAt: number; unread?: boolean };

function isHistoryEntry(value: unknown): value is HistoryEntry {
  return typeof value === 'object' && value !== null
    && 'key' in value && typeof value.key === 'string'
    && 'title' in value && typeof value.title === 'string'
    && 'printer' in value && typeof value.printer === 'string'
    && 'message' in value && typeof value.message === 'string'
    && 'shownAt' in value && typeof value.shownAt === 'number'
    && Number.isFinite(new Date(value.shownAt).getTime());
}

function recentUnique(entries: HistoryEntry[]) {
  const unique = new Map<string, HistoryEntry>();
  for (const entry of entries) {
    if (!unique.has(entry.key)) unique.set(entry.key, entry);
  }
  return [...unique.values()].sort((a, b) => b.shownAt - a.shownAt).slice(0, historyLimit);
}

function readHistory(): HistoryEntry[] | null {
  try {
    const saved: unknown = JSON.parse(window.localStorage.getItem(storageKey) ?? '[]');
    return Array.isArray(saved) ? recentUnique(saved.filter(isHistoryEntry)) : [];
  } catch {
    return null;
  }
}

export function useNotificationHistory() {
  const [history, setHistory] = useState(() => readHistory() ?? []);
  const current = useRef(history);
  const hasUnsavedHistory = useRef(false);

  useEffect(() => {
    function sync(event: StorageEvent) {
      if (event.key !== storageKey && event.key !== null) return;
      if (hasUnsavedHistory.current) return;
      const saved = readHistory();
      if (saved === null) return;
      current.current = saved;
      setHistory(saved);
    }
    window.addEventListener('storage', sync);
    return () => window.removeEventListener('storage', sync);
  }, []);

  const updateHistory = useCallback((next: HistoryEntry[], persist: boolean) => {
    current.current = next;
    setHistory(next);
    if (!persist) return;
    try {
      window.localStorage.setItem(storageKey, JSON.stringify(next));
      hasUnsavedHistory.current = false;
    } catch {
      // The current page can still display warnings when storage is unavailable.
      hasUnsavedHistory.current = true;
    }
  }, []);

  const latestHistory = useCallback(() => (
    hasUnsavedHistory.current ? current.current : readHistory() ?? current.current
  ), []);

  const record = useCallback((warnings: Warning[]) => {
    const previous = latestHistory();
    const known = new Set(previous.map(entry => entry.key));
    const shownAt = Date.now();
    const additions = warnings.filter(warning => !known.has(warning.key))
      .map(warning => ({ ...warning, shownAt, unread: true })).reverse();
    updateHistory(recentUnique([...additions, ...previous]), additions.length > 0);
  }, [latestHistory, updateHistory]);

  const dismissWarning = useCallback((key: string) => {
    updateHistory(latestHistory().filter(entry => entry.key !== key), true);
  }, [latestHistory, updateHistory]);

  const markRead = useCallback(() => {
    const previous = latestHistory();
    const hasUnread = previous.some(entry => entry.unread === true);
    const next = hasUnread ? previous.map(entry => (
      entry.unread === true ? { ...entry, unread: false } : entry
    )) : previous;
    updateHistory(next, hasUnread);
  }, [latestHistory, updateHistory]);

  return { history, record, dismissWarning, markRead };
}

export function NotificationHistory({ history, onDismiss, onRead }: {
  history: HistoryEntry[];
  onDismiss: (key: string) => void;
  onRead: () => void;
}) {
  const [open, setOpen] = useState(false);
  const content = useRef<HTMLDivElement>(null);
  const unreadCount = history.filter(entry => entry.unread === true).length;
  const showBadge = !open && unreadCount > 0;

  useEffect(() => {
    if (open && unreadCount > 0) onRead();
  }, [open, unreadCount, onRead]);

  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      <Popover.Trigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className="settings-button notification-button"
          aria-label="Notifications"
          aria-description={showBadge ? `${unreadCount} unread ${unreadCount === 1 ? 'warning' : 'warnings'}` : undefined}
          title="Notifications"
        >
          <Bell size={18} aria-hidden="true" />
          {showBadge && <span className="notification-badge" aria-hidden="true">{unreadCount}</span>}
        </Button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          ref={content}
          className="notification-history"
          aria-label="Notifications"
          align="end"
          sideOffset={8}
          collisionPadding={8}
          onKeyDown={event => {
            // A toast that appears after the popover opens can become Radix's top dismissable layer.
            if (event.key === 'Escape') {
              event.preventDefault();
              setOpen(false);
            }
          }}
        >
          <h2>Notifications</h2>
          {history.length ? (
            <ol role="list" aria-label="Recent warnings" tabIndex={0}>
              {history.map(entry => (
                <li key={entry.key}>
                  <div className="notification-history-copy">
                    <div className="notification-history-heading">
                      <strong>{entry.title}</strong>
                      <time dateTime={new Date(entry.shownAt).toISOString()}>{timeFormat.format(entry.shownAt)}</time>
                    </div>
                    <div className="notification-history-printer">{entry.printer}</div>
                    <div>{entry.message}</div>
                  </div>
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    className="settings-button"
                    aria-label={`Dismiss warning: ${entry.message} (${entry.printer})`}
                    onClick={() => {
                      content.current?.focus({ preventScroll: true });
                      onDismiss(entry.key);
                    }}
                  >
                    <X size={15} aria-hidden="true" />
                  </Button>
                </li>
              ))}
            </ol>
          ) : (
            <p>No recent warnings</p>
          )}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
