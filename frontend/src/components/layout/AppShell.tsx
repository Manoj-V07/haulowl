import { useMemo, useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Bell,
  Bot,
  ChevronRight,
  Compass,
  FileText,
  FlaskConical,
  LayoutDashboard,
  LogOut,
  Map as MapIcon,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Route as RouteIcon,
  Search,
  Settings,
  ShieldAlert,
  Sparkles,
  Truck,
  UserCheck,
  Wrench,
} from 'lucide-react';
import { toast } from 'sonner';
import { api } from '@/lib/api';
import { cn, formatRelativeTime } from '@/lib/utils';
import { useAuthStore } from '@/store/authStore';
import { useRealtimeStream } from '@/hooks/useRealtimeStream';
import { HaulOwlLogo } from '@/components/shared/HaulOwlLogo';
import { ConnectionBadge } from '@/components/shared/StatusBadges';
import type { UserRole } from '@/types/haulowl';
import { useQueryClient } from '@tanstack/react-query';

interface NavItem {
  label: string;
  to: string;
  icon: typeof LayoutDashboard;
  roles: UserRole[];
  badgeKey?: 'notifications';
}

interface NavGroup {
  title: string;
  items: NavItem[];
}

const NAV_GROUPS: NavGroup[] = [
  {
    title: 'Overview',
    items: [
      { label: 'Dashboard', to: '/', icon: LayoutDashboard, roles: ['dispatcher'] },
      {
        label: 'Driver Command',
        to: '/driver',
        icon: Compass,
        roles: ['driver', 'dispatcher'],
      },
    ],
  },
  {
    title: 'Fleet Operations',
    items: [
      { label: 'Live Fleet', to: '/live-fleet', icon: MapIcon, roles: ['dispatcher'] },
      { label: 'Vehicles', to: '/vehicles', icon: Truck, roles: ['dispatcher', 'driver', 'fleet_operator'] },
      { label: 'Drivers', to: '/drivers', icon: UserCheck, roles: ['dispatcher'] },
      { label: 'Trips & Dispatch', to: '/trips', icon: RouteIcon, roles: ['dispatcher', 'fleet_operator'] },
    ],
  },
  {
    title: 'Intelligence',
    items: [
      { label: 'AI Agent Centre', to: '/agents', icon: Bot, roles: ['dispatcher'] },
      { label: 'Incident Centre', to: '/incidents', icon: AlertTriangle, roles: ['dispatcher'] },
      { label: 'Recovery Centre', to: '/recovery', icon: Wrench, roles: ['dispatcher'] },
      { label: 'Route Safety', to: '/safety', icon: ShieldAlert, roles: ['dispatcher', 'driver'] },
      { label: 'Smart Stops', to: '/smart-stops', icon: Sparkles, roles: ['dispatcher', 'driver'] },
    ],
  },
  {
    title: 'Management',
    items: [
      { label: 'Analytics', to: '/analytics', icon: BarChart3, roles: ['dispatcher'] },
      {
        label: 'Notifications',
        to: '/notifications',
        icon: Bell,
        roles: ['dispatcher', 'driver', 'fleet_operator'],
        badgeKey: 'notifications',
      },
      { label: 'Audit Logs', to: '/audit-logs', icon: FileText, roles: ['dispatcher'] },
      { label: 'Settings', to: '/settings', icon: Settings, roles: ['dispatcher', 'driver', 'fleet_operator'] },
    ],
  },
];

const ROUTE_TITLES: Record<string, string> = {
  '/': 'Fleet Operations Dashboard',
  '/driver': 'Driver Command Centre',
  '/live-fleet': 'Live Fleet Radar',
  '/vehicles': 'Vehicles & Digital Twin',
  '/drivers': 'Driver Sessions & Co-Pilot',
  '/trips': 'Trips & Dispatch Timeline',
  '/agents': 'AI Agent Command Centre',
  '/incidents': 'Incident Management Centre',
  '/recovery': 'Recovery Operations Centre',
  '/safety': 'Route Safety Intelligence',
  '/smart-stops': 'Smart Stop Intelligence',
  '/analytics': 'Fleet Analytics & Performance',
  '/notifications': 'Notifications Centre',
  '/audit-logs': 'Cryptographic Audit Journal',
  '/settings': 'Platform Settings & Policies',
};

export function AppShell() {
  useRealtimeStream();
  const {
    role,
    vehicleId,
    sidebarCollapsed,
    toggleSidebar,
    wsStatus,
    lastHeartbeatAt,
    notifications,
    clearSession,
  } = useAuthStore();
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [mobileOpen, setMobileOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [simulating, setSimulating] = useState(false);

  const unreadCount = useMemo(
    () => notifications.filter((n) => !n.read).length,
    [notifications]
  );

  const visibleGroups = useMemo(() => {
    if (!role) return [];
    return NAV_GROUPS.map((group) => ({
      ...group,
      items: group.items.filter((item) => item.roles.includes(role)),
    })).filter((group) => group.items.length > 0);
  }, [role]);

  const pageTitle = useMemo(() => {
    const exact = ROUTE_TITLES[location.pathname];
    if (exact) return exact;
    if (location.pathname.startsWith('/vehicles/')) return 'Vehicle Digital Twin';
    if (location.pathname.startsWith('/incidents/')) return 'Incident Dossier';
    if (location.pathname.startsWith('/driver/')) return 'Driver Command Centre';
    return 'HaulOwl';
  }, [location.pathname]);

  const handleGlobalSearch = (e: React.FormEvent) => {
    e.preventDefault();
    const q = searchQuery.trim();
    if (!q) return;
    if (q.toUpperCase().startsWith('INC-')) {
      navigate(`/incidents/${encodeURIComponent(q.toUpperCase())}`);
    } else if (role === 'dispatcher') {
      navigate(`/live-fleet?search=${encodeURIComponent(q)}`);
    } else {
      navigate(`/vehicles`);
    }
  };

  const handleRunSimulation = async () => {
    setSimulating(true);
    try {
      await api.runSimulation({
        scenario: 'all',
        include_safety_hazards: true,
        assign_routes: true,
      });
      toast.success('Corridor simulation injected (Diesel Dry Van, BEV, Reefer + Hazards)');
      queryClient.invalidateQueries();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Simulation failed');
    } finally {
      setSimulating(false);
    }
  };

  const renderSidebarContent = (isMobile = false) => (
    <div className="flex h-full flex-col bg-[#0B111B] border-r border-[#202C39]">
      <div className="flex h-14 items-center justify-between border-b border-[#202C39] px-3">
        <Link to={role === 'driver' ? '/driver' : '/'} className="min-w-0">
          <HaulOwlLogo collapsed={!isMobile && sidebarCollapsed} />
        </Link>
        {!isMobile && (
          <button
            type="button"
            onClick={toggleSidebar}
            className="rounded-md p-1.5 text-[#64748B] hover:bg-[#16212D] hover:text-[#F1F5F9]"
            title={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          >
            {sidebarCollapsed ? (
              <PanelLeftOpen className="h-4 w-4" />
            ) : (
              <PanelLeftClose className="h-4 w-4" />
            )}
          </button>
        )}
      </div>

      <nav className="flex-1 overflow-y-auto px-2.5 py-3 space-y-5">
        {visibleGroups.map((group) => (
          <div key={group.title}>
            {(!sidebarCollapsed || isMobile) && (
              <p className="mb-1.5 px-2.5 font-mono-tech text-[10px] font-semibold uppercase tracking-[0.14em] text-[#64748B]">
                {group.title}
              </p>
            )}
            <div className="space-y-0.5">
              {group.items.map((item) => {
                const Icon = item.icon;
                const badge = item.badgeKey === 'notifications' && unreadCount > 0 ? unreadCount : null;
                return (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    end={item.to === '/'}
                    onClick={() => isMobile && setMobileOpen(false)}
                    className={({ isActive }) =>
                      cn(
                        'flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] font-medium transition-colors',
                        isActive
                          ? 'bg-[#3975FF]/15 text-[#F1F5F9] border border-[#3975FF]/40 shadow-[inset_3px_0_0_#00C8F5]'
                          : 'text-[#94A3B8] border border-transparent hover:bg-[#16212D]/70 hover:text-[#F1F5F9]',
                        !isMobile && sidebarCollapsed && 'justify-center px-2'
                      )
                    }
                    title={!isMobile && sidebarCollapsed ? item.label : undefined}
                  >
                    <Icon className="h-4 w-4 shrink-0" strokeWidth={1.8} />
                    {(!sidebarCollapsed || isMobile) && (
                      <span className="flex-1 truncate">{item.label}</span>
                    )}
                    {badge !== null && (!sidebarCollapsed || isMobile) && (
                      <span className="rounded-full bg-[#EF4444] px-1.5 py-0.5 font-mono-tech text-[10px] font-semibold text-white">
                        {badge}
                      </span>
                    )}
                  </NavLink>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      {/* Bottom Session Info */}
      <div className="border-t border-[#202C39] p-2.5">
        {role === 'dispatcher' && (!sidebarCollapsed || isMobile) && (
          <button
            type="button"
            disabled={simulating}
            onClick={handleRunSimulation}
            className="mb-2 flex w-full items-center justify-center gap-1.5 rounded-lg border border-[#A78BFA]/35 bg-[#A78BFA]/10 px-2.5 py-1.5 font-mono-tech text-[11px] font-medium text-[#A78BFA] hover:bg-[#A78BFA]/20 disabled:opacity-50"
          >
            <FlaskConical className="h-3.5 w-3.5" />
            {simulating ? 'Seeding Corridor...' : 'Run Corridor Sim'}
          </button>
        )}

        <div
          className={cn(
            'flex items-center justify-between gap-2 rounded-lg border border-[#202C39] bg-[#111923] px-2.5 py-2',
            !isMobile && sidebarCollapsed && 'justify-center px-1.5'
          )}
        >
          {(!sidebarCollapsed || isMobile) && (
            <div className="min-w-0">
              <p className="truncate font-display text-xs font-semibold text-[#F1F5F9] capitalize">
                {role?.replace('_', ' ')}
              </p>
              <p className="truncate font-mono-tech text-[10px] text-[#64748B]">
                {vehicleId ? `Vehicle ${vehicleId}` : 'Corridor Command'}
              </p>
            </div>
          )}
          <button
            type="button"
            onClick={() => {
              clearSession();
              navigate('/login');
            }}
            title="Sign out"
            className="rounded-md p-1.5 text-[#94A3B8] hover:bg-[#16212D] hover:text-[#EF4444]"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex h-screen w-full overflow-hidden bg-[#080D14] text-[#F1F5F9]">
      {/* Desktop Sidebar */}
      <aside
        className={cn(
          'hidden md:block shrink-0 transition-all duration-200',
          sidebarCollapsed ? 'w-16' : 'w-60'
        )}
      >
        {renderSidebarContent(false)}
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex md:hidden">
          <div className="w-64 h-full">{renderSidebarContent(true)}</div>
          <div className="flex-1 bg-black/65" onClick={() => setMobileOpen(false)} />
        </div>
      )}

      {/* Main Content Column */}
      <div className="flex flex-1 flex-col min-w-0 overflow-hidden">
        {/* Top Bar */}
        <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-[#202C39] bg-[#0B111B]/95 px-4">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="rounded-md p-1.5 text-[#94A3B8] hover:bg-[#16212D] md:hidden"
              aria-label="Open menu"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div className="hidden sm:flex items-center gap-1.5 text-xs text-[#64748B] truncate">
              <span className="font-mono-tech uppercase tracking-wider text-[#64748B]">HaulOwl</span>
              <ChevronRight className="h-3.5 w-3.5" />
              <span className="font-display font-semibold text-[#F1F5F9] truncate">{pageTitle}</span>
            </div>
          </div>

          {/* Global Search */}
          <form onSubmit={handleGlobalSearch} className="hidden lg:flex flex-1 max-w-md items-center">
            <div className="relative w-full">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#64748B]" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search vehicle ID, incident ID (INC-...), or route..."
                className="w-full rounded-lg border border-[#202C39] bg-[#111923] py-1.5 pl-8 pr-12 text-xs text-[#F1F5F9] placeholder:text-[#64748B] focus:border-[#00C8F5]/60 focus:outline-none"
              />
              <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 rounded border border-[#202C39] bg-[#080D14] px-1.5 py-0.5 font-mono-tech text-[10px] text-[#64748B]">
                Enter
              </span>
            </div>
          </form>

          {/* Status & Notification Controls */}
          <div className="flex items-center gap-2.5">
            <div className="hidden sm:flex items-center gap-2">
              <ConnectionBadge status={wsStatus} />
              {lastHeartbeatAt && (
                <span className="hidden xl:inline font-mono-tech text-[10px] text-[#64748B]">
                  Sync {formatRelativeTime(lastHeartbeatAt)}
                </span>
              )}
            </div>

            <Link
              to="/notifications"
              className="relative rounded-lg border border-[#202C39] bg-[#111923] p-1.5 text-[#94A3B8] hover:border-[#00C8F5]/40 hover:text-[#F1F5F9]"
              title="Notifications"
            >
              <Bell className="h-4 w-4" />
              {unreadCount > 0 && (
                <span className="absolute -right-1 -top-1 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-[#EF4444] px-1 font-mono-tech text-[9px] font-bold text-white">
                  {unreadCount}
                </span>
              )}
            </Link>

            <Link
              to="/settings"
              className="hidden sm:flex items-center gap-2 rounded-lg border border-[#202C39] bg-[#111923] px-2.5 py-1 hover:border-[#00C8F5]/40"
            >
              <Activity className="h-3.5 w-3.5 text-[#00C8F5]" />
              <span className="font-mono-tech text-[11px] font-medium text-[#F1F5F9] uppercase">
                {vehicleId || role || 'GUEST'}
              </span>
            </Link>
          </div>
        </header>

        {/* Main Scrollable Page Viewport */}
        <main className="flex-1 overflow-y-auto p-4 lg:p-5">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
