import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FlaskConical,
  Radio,
  ShieldAlert,
  WifiOff,
} from 'lucide-react';
import { cn, formatRelativeTime, incidentStatusMeta, isTelemetryStale, urgencyMeta } from '@/lib/utils';
import type { IncidentStatus, UrgencyTier } from '@/types/haulowl';
import type { WsConnectionStatus } from '@/store/authStore';

export function SeverityBadge({ tier }: { tier?: UrgencyTier }) {
  const m = urgencyMeta(tier);
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 font-mono-tech text-[11px] font-medium uppercase tracking-wide',
        m.bg,
        m.text,
        m.border
      )}
    >
      <span className={cn('h-1.5 w-1.5 rounded-full', m.dot)} />
      {m.label}
    </span>
  );
}

export function IncidentStatusBadge({ status }: { status: IncidentStatus }) {
  const m = incidentStatusMeta(status);
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-md border px-2 py-0.5 font-mono-tech text-[11px] font-medium uppercase tracking-wide',
        m.cls
      )}
    >
      {status === 'CLOSED' ? <CheckCircle2 className="h-3 w-3" /> : <Clock className="h-3 w-3" />}
      {m.label}
    </span>
  );
}

export function SimulatedBadge({ className }: { className?: string }) {
  return (
    <span
      title="Data originates from HaulOwl TelemetrySimulator"
      className={cn(
        'inline-flex items-center gap-1 rounded-md border border-[#A78BFA]/40 bg-[#A78BFA]/12 px-1.5 py-0.5 font-mono-tech text-[10px] font-medium uppercase tracking-wider text-[#A78BFA]',
        className
      )}
    >
      <FlaskConical className="h-3 w-3" />
      SIMULATED
    </span>
  );
}

export function FreshnessBadge({
  observedAt,
  maxAgeSec = 120,
}: {
  observedAt: string | null | undefined;
  maxAgeSec?: number;
}) {
  const stale = isTelemetryStale(observedAt, maxAgeSec);
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 font-mono-tech text-[10px]',
        stale
          ? 'border-[#F59E0B]/35 bg-[#F59E0B]/10 text-[#F59E0B]'
          : 'border-[#22C55E]/35 bg-[#22C55E]/10 text-[#22C55E]'
      )}
    >
      {stale ? <AlertTriangle className="h-2.5 w-2.5" /> : <Radio className="h-2.5 w-2.5" />}
      {observedAt ? `${stale ? 'Stale' : 'Live'} · ${formatRelativeTime(observedAt)}` : 'No Telemetry'}
    </span>
  );
}

export function ConnectionBadge({ status }: { status: WsConnectionStatus }) {
  const config: Record<WsConnectionStatus, { label: string; cls: string; icon: typeof Radio }> = {
    connected: {
      label: 'Live Stream',
      cls: 'border-[#22C55E]/35 bg-[#22C55E]/10 text-[#22C55E]',
      icon: Radio,
    },
    connecting: {
      label: 'Connecting',
      cls: 'border-[#00C8F5]/35 bg-[#00C8F5]/10 text-[#00C8F5]',
      icon: Radio,
    },
    reconnecting: {
      label: 'Reconnecting',
      cls: 'border-[#F59E0B]/35 bg-[#F59E0B]/10 text-[#F59E0B]',
      icon: ShieldAlert,
    },
    disconnected: {
      label: 'Offline',
      cls: 'border-[#64748B]/35 bg-[#64748B]/10 text-[#94A3B8]',
      icon: WifiOff,
    },
  };
  const { label, cls, icon: Icon } = config[status];
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-md border px-2 py-1 font-mono-tech text-[11px] font-medium',
        cls
      )}
    >
      <Icon className={cn('h-3 w-3', status === 'connected' && 'animate-pulse')} />
      {label}
    </span>
  );
}
