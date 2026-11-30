import { ChevronDown } from 'lucide-react';
import { Accordion } from 'radix-ui';
import type { NotificationType } from '@/api';
import { Checkbox } from '@/components/ui/checkbox';

const channels = [
  { key: 'discord', label: 'Discord' },
  { key: 'toast', label: 'Dashboard toasts' },
] as const;

export type NotificationChannel = typeof channels[number]['key'];
export type NotificationChoices = Partial<Record<NotificationChannel, Record<string, boolean>>>;

const categories = [
  { key: 'toner', label: 'Toner & ink' },
  { key: 'paper', label: 'Paper & trays' },
  { key: 'status', label: 'Printer status & connectivity' },
  { key: 'reported', label: 'Printer-specific alerts' },
  { key: 'hardware', label: 'General printer hardware' },
  { key: 'media', label: 'Paper handling equipment' },
  { key: 'engine', label: 'Print engine' },
  { key: 'supplies', label: 'Print supplies & waste' },
  { key: 'finishing', label: 'Finishing equipment' },
  { key: 'scanning', label: 'Scanner & fax' },
] as const;

type Category = typeof categories[number]['key'];

function categoryFor(key: string): Category {
  if (key.startsWith('supply_')) return 'toner';
  if (key.startsWith('paper_')) return 'paper';
  if (key.startsWith('reported_')) return 'reported';
  if (!key.startsWith('snmp_')) return 'status';

  // Standard Printer MIB alert codes use ranges for each kind of equipment.
  const code = Number(key.slice(5));
  if (code >= 30200 && code < 31900) return 'finishing';
  switch (Math.floor(code / 100)) {
    case 8:
    case 9:
    case 13:
      return 'media';
    case 10:
    case 15:
      return 'engine';
    case 11:
      return 'supplies';
    case 51:
    case 52:
    case 61:
      return 'scanning';
    default:
      return 'hardware';
  }
}

export function NotificationPreferences({ types, choices, onToggle }: {
  types: NotificationType[];
  choices: NotificationChoices;
  onToggle: (channel: NotificationChannel, type: NotificationType, checked: boolean) => void;
}) {
  const grouped = new Map<Category, NotificationType[]>();
  for (const type of types) {
    const category = categoryFor(type.key);
    const alerts = grouped.get(category);
    if (alerts) alerts.push(type);
    else grouped.set(category, [type]);
  }

  return (
    <section className="notification-settings" aria-label="Notification preferences">
      <h3>Alert notifications</h3>
      <Accordion.Root type="multiple" defaultValue={['toner', 'paper', 'status']}>
        {categories.map(({ key, label }) => {
          const alerts = grouped.get(key);
          if (!alerts?.length) return null;
          return (
            <Accordion.Item className="notification-category" key={key} value={key}>
              <Accordion.Header asChild>
                <h4>
                  <Accordion.Trigger className="notification-category-trigger">
                    {label}
                    <ChevronDown size={15} aria-hidden="true" />
                  </Accordion.Trigger>
                </h4>
              </Accordion.Header>
              <Accordion.Content>
                <table className="notification-preferences">
                  <caption className="sr-only">{label}</caption>
                  <thead>
                    <tr>
                      <th scope="col">Alert type</th>
                      {channels.map(channel => <th scope="col" key={channel.key}>{channel.label}</th>)}
                    </tr>
                  </thead>
                  <tbody>
                    {alerts.map(type => (
                      <tr key={type.key}>
                        <th scope="row">
                          {type.label}
                          {type.severity && <small>{type.severity}</small>}
                          {type.key.startsWith('snmp_') && <small>SNMP {type.key.slice(5)}</small>}
                        </th>
                        {channels.map(channel => (
                          <td key={channel.key}>
                            <Checkbox
                              checked={choices[channel.key]?.[type.key] ?? type[channel.key] ?? 'indeterminate'}
                              onCheckedChange={checked => onToggle(channel.key, type, checked === true)}
                              aria-label={`${channel.label}: ${type.label}`}
                            />
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Accordion.Content>
            </Accordion.Item>
          );
        })}
      </Accordion.Root>
    </section>
  );
}
