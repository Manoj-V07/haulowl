import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertTriangle, Bell, CheckCheck, Info, ShieldAlert, Wrench } from 'lucide-react';
import { cn, formatRelativeTime, formatTimestamp } from '@/lib/utils';
import { useAuthStore, type NotificationItem } from '@/store/authStore';
import { EmptyState } from '@/components/shared/States';

export function NotificationsPage() {
  const { notifications, markNotificationRead, markAllNotificationsRead, role } = useAuthStore();
  const [category, setCategory] = useState<NotificationItem['category'] | 'all'>('all');
  const [unreadOnly, setUnreadOnly] = useState(false);

  const filtered = useMemo(() => {
    return notifications.filter((n) => {
      if (category !== 'all' && n.category !== category) return false;
      if (unreadOnly && n.read) return false;
      return true;
    });
  }, [notifications, category, unreadOnly]);

  const iconFor = (n: NotificationItem) => {
    if (n.category === 'incident') return AlertTriangle;
    if (n.category === 'recovery') return Wrench;
    if (n.category === 'safety') return ShieldAlert;
    return Info;
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
            Notifications Centre
          </h1>
          <p className="text-xs text-[#94A3B8]">
            Real-time vehicle alerts, incident triggers, recovery updates, and safety escalations.
          </p>
        </div>

        <button
          type="button"
          onClick={markAllNotificationsRead}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[#202C39] bg-[#111923] px-3 py-1.5 text-xs font-medium text-[#F1F5F9] hover:border-[#00C8F5]/50"
        >
          <CheckCheck className="h-3.5 w-3.5 text-[#22C55E]" />
          Mark All Read
        </button>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-[#202C39] bg-[#111923] p-3">
        <div className="flex flex-wrap gap-1.5">
          {(['all', 'incident', 'recovery', 'safety', 'agent', 'system'] as const).map((cat) => (
            <button
              key={cat}
              type="button"
              onClick={() => setCategory(cat)}
              className={cn(
                'rounded-lg border px-2.5 py-1 font-mono-tech text-[11px] uppercase',
                category === cat
                  ? 'border-[#3975FF] bg-[#3975FF]/15 text-[#F1F5F9]'
                  : 'border-[#202C39] bg-[#0B111B] text-[#94A3B8]'
              )}
            >
              {cat}
            </button>
          ))}
        </div>

        <label className="flex cursor-pointer items-center gap-2 text-xs text-[#94A3B8]">
          <input
            type="checkbox"
            checked={unreadOnly}
            onChange={(e) => setUnreadOnly(e.target.checked)}
            className="accent-[#00C8F5]"
          />
          Unread only
        </label>
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          title="No notifications"
          description="Live notifications appear automatically as WebSocket domain events arrive."
        />
      ) : (
        <div className="space-y-2">
          {filtered.map((n) => {
            const Icon = iconFor(n);
            const borderCls =
              n.severity === 'critical'
                ? 'border-[#EF4444]/40'
                : n.severity === 'warning'
                ? 'border-[#F59E0B]/40'
                : 'border-[#202C39]';
            return (
              <div
                key={n.id}
                onClick={() => markNotificationRead(n.id)}
                className={cn(
                  'flex cursor-pointer items-start justify-between gap-3 rounded-[10px] border bg-[#111923] p-3.5 transition hover:bg-[#16212D]/60',
                  borderCls,
                  !n.read && 'shadow-[inset_3px_0_0_#00C8F5]'
                )}
              >
                <div className="flex items-start gap-3">
                  <div
                    className={cn(
                      'mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border',
                      n.severity === 'critical'
                        ? 'border-[#EF4444]/35 bg-[#EF4444]/10 text-[#EF4444]'
                        : n.severity === 'warning'
                        ? 'border-[#F59E0B]/35 bg-[#F59E0B]/10 text-[#F59E0B]'
                        : 'border-[#00C8F5]/35 bg-[#00C8F5]/10 text-[#00C8F5]'
                    )}
                  >
                    <Icon className="h-4 w-4" />
                  </div>
                  <div>
                    <div className="flex items-center gap-2">
                      <p className="font-display text-xs font-bold text-[#F1F5F9]">{n.title}</p>
                      {!n.read && (
                        <span className="h-1.5 w-1.5 rounded-full bg-[#00C8F5]" />
                      )}
                    </div>
                    <p className="mt-0.5 text-xs text-[#94A3B8]">{n.message}</p>
                    {role === 'dispatcher' && n.incidentId && (
                      <Link
                        to={`/incidents/${encodeURIComponent(n.incidentId)}`}
                        onClick={(e) => e.stopPropagation()}
                        className="mt-1.5 inline-block font-mono-tech text-[11px] text-[#00C8F5] hover:underline"
                      >
                        Inspect {n.incidentId} →
                      </Link>
                    )}
                  </div>
                </div>
                <span
                  title={formatTimestamp(n.timestamp)}
                  className="shrink-0 font-mono-tech text-[10px] text-[#64748B]"
                >
                  {formatRelativeTime(n.timestamp)}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
