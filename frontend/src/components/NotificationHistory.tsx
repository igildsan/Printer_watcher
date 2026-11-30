import { useCallback, useEffect, useRef, useState } from 'react';
import { Bell, X } from 'lucide-react';
import { Popover } from 'radix-ui';
import { Button } from '@/components/ui/button';

const storageKey = 'printer-watcher:notification-history:v1';
const historyLimit = 10;
const timeFormat = new Intl.DateTimeFormat('en-GB', { dateStyle: 'medium', timeStyle: 'short' });

type Warning = { key: string; title: string; printer: string; message: string };
type HistoryEntry = Warning & { shownAt: number };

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

function readHistory(): HistoryEntry[] {
  try {
    const saved: unknown = JSON.parse(window.localStorage.getItem(storageKey) ?? '[]');
    return Array.isArray(saved) ? recentUnique(saved.filter(isHistoryEntry)) : [];
  } catch {
    return [];
  }
}

export function useNotificationHistory() {
  const [history, setHistory] = useState(readHistory);
  const current = useRef(history);

  useEffect(() => {
    function sync(event: StorageEvent) {
      if (event.key !== storageKey && event.key !== null) return;
      current.current = readHistory();
      setHistory(current.current);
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
    } catch {
      // The current page can still display warnings when storage is unavailable.
    }
  }, []);

  const record = useCallback((warnings: Warning[]) => {
    const previous = recentUnique([...readHistory(), ...current.current]);
    const known = new Set(previous.map(entry => entry.key));
    const shownAt = Date.now();
    const additions = warnings.filter(warning => !known.has(warning.key))
      .map(warning => ({ ...warning, shownAt })).reverse();
    updateHistory(recentUnique([...additions, ...previous]), additions.length > 0);
  }, [updateHistory]);

  const dismissWarning = useCallback((key: string) => {
    const previous = recentUnique([...readHistory(), ...current.current]);
    updateHistory(previous.filter(entry => entry.key !== key), true);
  }, [updateHistory]);

  return { history, record, dismissWarning };
}

export function NotificationHistory({ history, onDismiss }: {
  history: HistoryEntry[];
  onDismiss: (key: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const content = useRef<HTMLDivElement>(null);

  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      <Popover.Trigger asChild>
        <Button variant="ghost" size="icon" className="settings-button" aria-label="Notifications" title="Notifications">
          <Bell size={18} aria-hidden="true" />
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
