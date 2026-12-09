import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Cpu, KeyRound, ShieldCheck, Truck, UserCheck } from 'lucide-react';
import { toast } from 'sonner';
import { api } from '@/lib/api';
import { useAuthStore } from '@/store/authStore';
import { HaulOwlLogo } from '@/components/shared/HaulOwlLogo';
import type { UserRole } from '@/types/haulowl';

export function LoginPage() {
  const navigate = useNavigate();
  const { setSession } = useAuthStore();
  const [roleHint, setRoleHint] = useState<UserRole>('dispatcher');
  const [token, setToken] = useState('');
  const [vehicleId, setVehicleId] = useState('');
  const [loading, setLoading] = useState(false);
  const [enrolledVehicles, setEnrolledVehicles] = useState<string[]>([]);
  const [serverStatus, setServerStatus] = useState<{
    dispatcher_configured: boolean;
    storage_backend: string;
    booking_gateway_configured: boolean;
  } | null>(null);

  useEffect(() => {
    api
      .getAuthConfig()
      .then((cfg) => {
        setServerStatus(cfg);
        setEnrolledVehicles(cfg.enrolled_driver_vehicles || []);
        if (cfg.enrolled_driver_vehicles?.length) {
          setVehicleId(cfg.enrolled_driver_vehicles[0]);
        }
      })
      .catch(() => {
        // Server might be starting or unreachable
      });
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token.trim()) {
      toast.error('Enter your HaulOwl bearer access token');
      return;
    }
    setLoading(true);
    try {
      const res = await api.verifyAuth({
        token: token.trim(),
        role_hint: roleHint,
        vehicle_id: roleHint === 'driver' && vehicleId.trim() ? vehicleId.trim() : undefined,
      });
      setSession({
        token: token.trim(),
        role: res.role,
        vehicleId: res.vehicle_id,
        capabilities: res.capabilities,
      });
      toast.success(`Authenticated as ${res.role}${res.vehicle_id ? ` (${res.vehicle_id})` : ''}`);
      navigate(res.role === 'driver' ? '/driver' : res.role === 'fleet_operator' ? '/vehicles' : '/');
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Authentication failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen w-full bg-[#080D14] text-[#F1F5F9] grid lg:grid-cols-12">
      {/* Left: Tactical Fleet Intelligence Visualization */}
      <div className="hidden lg:flex lg:col-span-7 flex-col justify-between border-r border-[#202C39] bg-[#0B111B] p-10 relative overflow-hidden">
        <div
          className="pointer-events-none absolute inset-0 opacity-25"
          style={{
            backgroundImage:
              'linear-gradient(to right, #202C39 1px, transparent 1px), linear-gradient(to bottom, #202C39 1px, transparent 1px)',
            backgroundSize: '36px 36px',
          }}
        />
        <div className="relative z-10">
          <HaulOwlLogo />
          <div className="mt-10 max-w-xl">
            <span className="inline-flex items-center gap-1.5 rounded-md border border-[#00C8F5]/30 bg-[#00C8F5]/10 px-2.5 py-1 font-mono-tech text-[11px] uppercase tracking-wider text-[#00C8F5]">
              <Cpu className="h-3.5 w-3.5" />
              9-Agent Autonomous Fleet Runtime
            </span>
            <h1 className="mt-4 font-display text-3xl font-bold tracking-tight text-[#F1F5F9]">
              Commercial Fleet Intelligence &amp; Closed-Loop Recovery
            </h1>
            <p className="mt-3 text-sm leading-relaxed text-[#94A3B8]">
              Unified telemetry monitoring, profile-aware risk scoring, OR-Tools recovery allocation,
              atomic booking sagas, and multilingual Loop B driver co-pilot along active freight corridors.
            </p>
          </div>
        </div>

        {/* Live Architecture Topology Summary */}
        <div className="relative z-10 grid grid-cols-2 gap-3 max-w-2xl">
          <div className="rounded-[10px] border border-[#202C39] bg-[#111923]/90 p-4">
            <p className="font-mono-tech text-[10px] uppercase tracking-wider text-[#A78BFA]">
              Loop A · Recovery Pipeline
            </p>
            <p className="mt-1 font-display text-sm font-semibold text-[#F1F5F9]">
              Agents 1–5 Autonomous Rescue
            </p>
            <p className="mt-1 text-xs text-[#94A3B8]">
              Domain-deduplicated dossiers, SLA/TTB/BEV risk scoring, PostGIS discovery, CP-SAT allocation &amp; dual-workstream closure.
            </p>
          </div>
          <div className="rounded-[10px] border border-[#202C39] bg-[#111923]/90 p-4">
            <p className="font-mono-tech text-[10px] uppercase tracking-wider text-[#00C8F5]">
              Loop B · Driver Co-Pilot
            </p>
            <p className="mt-1 font-display text-sm font-semibold text-[#F1F5F9]">
              Agents 6–9 Corridor Guidance
            </p>
            <p className="mt-1 text-xs text-[#94A3B8]">
              Energy reachability, joint dining &amp; verified parking ranking, Valhalla hysteresis map-matching &amp; theft/blackspot alerts.
            </p>
          </div>
        </div>

        <div className="relative z-10 flex items-center gap-4 font-mono-tech text-[11px] text-[#64748B]">
          <span>Storage: {serverStatus?.storage_backend ?? 'checking...'}</span>
          <span>·</span>
          <span>
            Booking Gateway: {serverStatus?.booking_gateway_configured ? 'Connected' : 'Read-only / Unconfigured'}
          </span>
        </div>
      </div>

      {/* Right: Bearer Token Authentication Form */}
      <div className="col-span-12 lg:col-span-5 flex flex-col justify-center p-6 sm:p-12">
        <div className="mx-auto w-full max-w-md">
          <div className="mb-8 lg:hidden">
            <HaulOwlLogo />
          </div>

          <h2 className="font-display text-xl font-bold text-[#F1F5F9]">Command Access</h2>
          <p className="mt-1 text-xs text-[#94A3B8]">
            Authenticate with your HaulOwl role token configured on the runtime server.
          </p>

          <form onSubmit={handleSubmit} className="mt-6 space-y-4">
            <div>
              <label className="mb-1.5 block font-mono-tech text-[11px] uppercase tracking-wider text-[#94A3B8]">
                Operational Role
              </label>
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    { id: 'dispatcher', label: 'Dispatcher', icon: ShieldCheck },
                    { id: 'driver', label: 'Driver', icon: Truck },
                    { id: 'fleet_operator', label: 'Fleet Ingest', icon: UserCheck },
                  ] as const
                ).map((r) => {
                  const Icon = r.icon;
                  const active = roleHint === r.id;
                  return (
                    <button
                      key={r.id}
                      type="button"
                      onClick={() => setRoleHint(r.id)}
                      className={`flex flex-col items-center gap-1 rounded-lg border px-2 py-2.5 text-xs font-medium transition ${
                        active
                          ? 'border-[#00C8F5] bg-[#00C8F5]/10 text-[#00C8F5]'
                          : 'border-[#202C39] bg-[#111923] text-[#94A3B8] hover:text-[#F1F5F9]'
                      }`}
                    >
                      <Icon className="h-4 w-4" />
                      <span>{r.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            {roleHint === 'driver' && (
              <div>
                <label
                  htmlFor="login-vehicle-id"
                  className="mb-1.5 block font-mono-tech text-[11px] uppercase tracking-wider text-[#94A3B8]"
                >
                  Assigned Vehicle ID
                </label>
                {enrolledVehicles.length > 0 ? (
                  <select
                    id="login-vehicle-id"
                    name="vehicle_id"
                    value={vehicleId}
                    onChange={(e) => setVehicleId(e.target.value)}
                    className="w-full rounded-lg border border-[#202C39] bg-[#111923] px-3 py-2 font-mono-tech text-xs text-[#F1F5F9] focus:border-[#00C8F5] focus:outline-none"
                  >
                    {enrolledVehicles.map((vid) => (
                      <option key={vid} value={vid}>
                        {vid}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    id="login-vehicle-id"
                    name="vehicle_id"
                    type="text"
                    value={vehicleId}
                    onChange={(e) => setVehicleId(e.target.value)}
                    placeholder="e.g. TN-57-DV-1042"
                    className="w-full rounded-lg border border-[#202C39] bg-[#111923] px-3 py-2 font-mono-tech text-xs text-[#F1F5F9] placeholder:text-[#64748B] focus:border-[#00C8F5] focus:outline-none"
                  />
                )}
              </div>
            )}

            <div>
              <label
                htmlFor="login-access-token"
                className="mb-1.5 block font-mono-tech text-[11px] uppercase tracking-wider text-[#94A3B8]"
              >
                Bearer Access Token
              </label>
              <div className="relative">
                <KeyRound className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                <input
                  id="login-access-token"
                  name="access_token"
                  type="password"
                  autoComplete="current-password"
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                  placeholder="Enter HAULOWL token..."
                  className="w-full rounded-lg border border-[#202C39] bg-[#111923] py-2 pl-9 pr-3 font-mono-tech text-xs text-[#F1F5F9] placeholder:text-[#64748B] focus:border-[#00C8F5] focus:outline-none"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={loading}
              className="w-full rounded-lg bg-[#C6F64E] py-2.5 text-xs font-semibold text-[#080D14] transition hover:bg-[#C6F64E]/90 disabled:opacity-50"
            >
              {loading ? 'Verifying Credentials...' : 'Sign In to HaulOwl'}
            </button>
          </form>

          {serverStatus && !serverStatus.dispatcher_configured && (
            <div className="mt-4 rounded-lg border border-[#F59E0B]/35 bg-[#F59E0B]/10 p-3 text-xs text-[#F59E0B]">
              Note: <code className="font-mono-tech">HAULOWL_DISPATCHER_TOKEN</code> is not set on the server.
              Start the backend with a dispatcher token to enable command centre access.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
