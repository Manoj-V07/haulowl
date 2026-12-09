import type { LucideIcon } from 'lucide-react';
import { Line, LineChart, ResponsiveContainer } from 'recharts';
import { cn } from '@/lib/utils';

interface KpiCardProps {
  title: string;
  value: string | number;
  subtitle?: string;
  icon: LucideIcon;
  accent?: 'cyan' | 'lime' | 'blue' | 'violet' | 'success' | 'warning' | 'critical';
  sparkline?: number[];
  onClick?: () => void;
  className?: string;
}

const ACCENT_STYLES: Record<NonNullable<KpiCardProps['accent']>, { icon: string; stroke: string }> = {
  cyan: { icon: 'text-[#00C8F5] bg-[#00C8F5]/10 border-[#00C8F5]/25', stroke: '#00C8F5' },
  lime: { icon: 'text-[#C6F64E] bg-[#C6F64E]/10 border-[#C6F64E]/25', stroke: '#C6F64E' },
  blue: { icon: 'text-[#3975FF] bg-[#3975FF]/10 border-[#3975FF]/25', stroke: '#3975FF' },
  violet: { icon: 'text-[#A78BFA] bg-[#A78BFA]/10 border-[#A78BFA]/25', stroke: '#A78BFA' },
  success: { icon: 'text-[#22C55E] bg-[#22C55E]/10 border-[#22C55E]/25', stroke: '#22C55E' },
  warning: { icon: 'text-[#F59E0B] bg-[#F59E0B]/10 border-[#F59E0B]/25', stroke: '#F59E0B' },
  critical: { icon: 'text-[#EF4444] bg-[#EF4444]/10 border-[#EF4444]/25', stroke: '#EF4444' },
};

export function KpiCard({
  title,
  value,
  subtitle,
  icon: Icon,
  accent = 'cyan',
  sparkline,
  onClick,
  className,
}: KpiCardProps) {
  const styles = ACCENT_STYLES[accent];
  const chartData = sparkline && sparkline.length > 1 ? sparkline.map((v, idx) => ({ idx, v })) : null;

  return (
    <div
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
      onClick={onClick}
      onKeyDown={(e) => {
        if (onClick && (e.key === 'Enter' || e.key === ' ')) {
          e.preventDefault();
          onClick();
        }
      }}
      className={cn(
        'group flex flex-col justify-between rounded-[10px] border border-[#202C39] bg-[#111923] p-3.5 transition-colors',
        onClick && 'cursor-pointer hover:border-[#00C8F5]/45 hover:bg-[#16212D]/70',
        className
      )}
    >
      <div className="flex items-start justify-between gap-2.5">
        <div className="flex items-center gap-2.5 min-w-0">
          <div
            className={cn(
              'flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border',
              styles.icon
            )}
          >
            <Icon className="h-4 w-4" strokeWidth={1.8} />
          </div>
          <div className="min-w-0">
            <p className="truncate text-[11px] font-medium uppercase tracking-wider text-[#94A3B8]">
              {title}
            </p>
            <p className="mt-0.5 font-display text-2xl font-bold leading-none tracking-tight text-[#F1F5F9]">
              {value}
            </p>
          </div>
        </div>
      </div>

      <div className="mt-2.5 flex items-end justify-between gap-2">
        <span className="truncate font-mono-tech text-[11px] text-[#64748B]">{subtitle ?? 'Live state'}</span>
        {chartData && (
          <div className="h-7 w-20 shrink-0">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartData}>
                <Line
                  type="monotone"
                  dataKey="v"
                  stroke={styles.stroke}
                  strokeWidth={1.75}
                  dot={false}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>
    </div>
  );
}
