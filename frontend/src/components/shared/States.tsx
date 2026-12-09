import { AlertTriangle, Inbox, RefreshCw } from 'lucide-react';
import { cn } from '@/lib/utils';

export function LoadingSkeleton({
  rows = 3,
  className,
}: {
  rows?: number;
  className?: string;
}) {
  return (
    <div className={cn('space-y-3', className)} aria-busy="true">
      {Array.from({ length: rows }).map((_, i) => (
        <div
          key={i}
          className="h-14 animate-pulse rounded-[10px] border border-[#202C39] bg-[#111923]"
        />
      ))}
    </div>
  );
}

export function EmptyState({
  title,
  description,
  action,
  className,
}: {
  title: string;
  description: string;
  action?: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        'flex flex-col items-center justify-center rounded-[10px] border border-dashed border-[#202C39] bg-[#111923]/60 px-6 py-10 text-center',
        className
      )}
    >
      <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg border border-[#202C39] bg-[#16212D] text-[#64748B]">
        <Inbox className="h-5 w-5" />
      </div>
      <h3 className="font-display text-sm font-semibold text-[#F1F5F9]">{title}</h3>
      <p className="mt-1 max-w-md text-xs text-[#94A3B8]">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function ErrorState({
  title = 'Unable to load data',
  error,
  onRetry,
  className,
}: {
  title?: string;
  error: unknown;
  onRetry?: () => void;
  className?: string;
}) {
  const message = error instanceof Error ? error.message : String(error ?? 'Unknown error');
  return (
    <div
      className={cn(
        'flex flex-col items-center justify-center rounded-[10px] border border-[#EF4444]/35 bg-[#EF4444]/5 px-6 py-8 text-center',
        className
      )}
    >
      <AlertTriangle className="mb-2 h-6 w-6 text-[#EF4444]" />
      <h3 className="font-display text-sm font-semibold text-[#F1F5F9]">{title}</h3>
      <p className="mt-1 max-w-md font-mono-tech text-xs text-[#94A3B8]">{message}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="mt-4 inline-flex items-center gap-1.5 rounded-lg border border-[#202C39] bg-[#16212D] px-3 py-1.5 text-xs font-medium text-[#F1F5F9] hover:border-[#00C8F5]/50"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Retry
        </button>
      )}
    </div>
  );
}

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = 'Confirm',
  tone = 'primary',
  loading = false,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  description: string;
  confirmLabel?: string;
  tone?: 'primary' | 'danger' | 'lime';
  loading?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  if (!open) return null;
  const confirmCls =
    tone === 'danger'
      ? 'bg-[#EF4444] text-white hover:bg-[#EF4444]/90'
      : tone === 'lime'
      ? 'bg-[#C6F64E] text-[#080D14] hover:bg-[#C6F64E]/90 font-semibold'
      : 'bg-[#3975FF] text-white hover:bg-[#3975FF]/90';

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
      <div className="w-full max-w-md rounded-[10px] border border-[#202C39] bg-[#111923] p-5 shadow-2xl">
        <h3 className="font-display text-base font-semibold text-[#F1F5F9]">{title}</h3>
        <p className="mt-2 text-xs leading-relaxed text-[#94A3B8]">{description}</p>
        <div className="mt-5 flex items-center justify-end gap-2">
          <button
            type="button"
            disabled={loading}
            onClick={onCancel}
            className="rounded-lg border border-[#202C39] bg-[#16212D] px-3.5 py-1.5 text-xs font-medium text-[#94A3B8] hover:text-[#F1F5F9]"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={loading}
            onClick={onConfirm}
            className={cn('rounded-lg px-3.5 py-1.5 text-xs font-medium transition', confirmCls)}
          >
            {loading ? 'Processing...' : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
