import { cn } from '@/lib/utils';

export function HaulOwlLogo({ collapsed = false, className }: { collapsed?: boolean; className?: string }) {
  return (
    <div className={cn('flex items-center gap-2.5 select-none', className)}>
      <div className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[#00C8F5]/35 bg-[#00C8F5]/10 shadow-[0_0_16px_rgba(0,200,245,0.16)]">
        <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.75">
          <path
            d="M4 9.5C4 6.5 7 4 12 4s8 2.5 8 5.5c0 4.5-3.2 8.5-8 10.5C7.2 18 4 14 4 9.5Z"
            className="text-[#00C8F5]"
          />
          <circle cx="9.25" cy="10" r="1.6" className="text-[#C6F64E]" />
          <circle cx="14.75" cy="10" r="1.6" className="text-[#C6F64E]" />
          <path d="M12 12.2v2.2" className="text-[#F1F5F9]" strokeLinecap="round" />
        </svg>
      </div>
      {!collapsed && (
        <div className="flex flex-col leading-none">
          <span className="font-display text-[15px] font-bold tracking-tight text-[#F1F5F9]">
            Haul<span className="text-[#00C8F5]">Owl</span>
          </span>
          <span className="font-mono-tech text-[9px] uppercase tracking-[0.16em] text-[#64748B]">
            Fleet Intelligence
          </span>
        </div>
      )}
    </div>
  );
}
