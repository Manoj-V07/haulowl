import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { KeyRound, ShieldCheck, Truck, UserCheck } from 'lucide-react';
import { toast } from 'sonner';
import { ApiError, api } from '@/lib/api';
import { useAuthStore } from '@/store/authStore';
import { HaulOwlLogo } from '@/components/shared/HaulOwlLogo';
import type { UserRole } from '@/types/haulowl';

export function LoginPage() {
  const navigate = useNavigate();
  const { setSession } = useAuthStore();
  const [roleHint, setRoleHint] = useState<UserRole>('dispatcher');
  const [credential, setCredential] = useState('');
  const [vehicleId, setVehicleId] = useState('');
  const [loading, setLoading] = useState(false);
  const isDriver = roleHint === 'driver';

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!credential.trim() || (isDriver && !vehicleId.trim())) {
      toast.error(isDriver ? 'Enter your vehicle ID and trip code.' : 'Enter your password.');
      return;
    }
    setLoading(true);
    try {
      const trip = isDriver ? await api.redeemTripCode(vehicleId.trim(), credential.trim()) : null;
      const token = trip?.token ?? credential.trim();
      const res = await api.verifyAuth({
        token,
        role_hint: roleHint,
        vehicle_id: trip?.vehicle_id,
      });
      setSession({ token, role: res.role, vehicleId: res.vehicle_id, capabilities: res.capabilities });
      navigate(res.role === 'driver' ? '/driver' : res.role === 'fleet_operator' ? '/vehicles' : '/');
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        toast.error(isDriver ? 'Check the vehicle ID and trip code with your dispatcher.' : 'Check your password and try again.');
      } else {
        toast.error('Unable to sign in right now. Please try again.');
      }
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
            <h1 className="font-display text-3xl font-bold tracking-tight">
              Manage your fleet and trips
            </h1>
            <p className="mt-3 text-sm leading-relaxed text-[#94A3B8]">
              Track vehicles, assign trips, and help drivers on the road.
            </p>
          </div>
        </div>
      </div>

      <div className="col-span-12 lg:col-span-5 flex flex-col justify-center p-6 sm:p-12">
        <div className="mx-auto w-full max-w-md">
          <div className="mb-8 lg:hidden">
            <HaulOwlLogo />
          </div>

          <h2 className="font-display text-xl font-bold text-[#F1F5F9]">Sign in to HaulOwl</h2>
          <p className="mt-1 text-xs text-[#94A3B8]">
            {isDriver ? 'Use the trip code shared by your dispatcher.' : 'Choose your role and enter your password.'}
          </p>

          <form onSubmit={handleSubmit} className="mt-6 space-y-4">
            <div>
              <label className="mb-1.5 block font-mono-tech text-[11px] uppercase tracking-wider text-[#94A3B8]">
                Role
              </label>
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    { id: 'dispatcher', label: 'Dispatcher', icon: ShieldCheck },
                    { id: 'driver', label: 'Driver', icon: Truck },
                    { id: 'fleet_operator', label: 'Fleet operator', icon: UserCheck },
                  ] as const
                ).map((r) => {
                  const Icon = r.icon;
                  const active = roleHint === r.id;
                  return (
                    <button
                      key={r.id}
                      type="button"
                      disabled={loading}
                      aria-pressed={active}
                      onClick={() => {
                        setRoleHint(r.id);
                        setCredential('');
                      }}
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

            {isDriver && (
              <div>
                <label
                  htmlFor="login-vehicle-id"
                  className="mb-1.5 block font-mono-tech text-[11px] uppercase tracking-wider text-[#94A3B8]"
                >
                  Assigned Vehicle ID
                </label>
                <input
                  id="login-vehicle-id"
                  name="vehicle_id"
                  type="text"
                  value={vehicleId}
                  onChange={(e) => setVehicleId(e.target.value)}
                  placeholder="e.g. TN-57-DV-1042"
                  className="w-full rounded-lg border border-[#202C39] bg-[#111923] px-3 py-2 font-mono-tech text-xs text-[#F1F5F9] placeholder:text-[#64748B] focus:border-[#00C8F5] focus:outline-none"
                />
              </div>
            )}

            <div>
              <label
                htmlFor="login-credential"
                className="mb-1.5 block font-mono-tech text-[11px] uppercase tracking-wider text-[#94A3B8]"
              >
                {isDriver ? 'Trip code' : 'Password'}
              </label>
              <div className="relative">
                <KeyRound className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                <input
                  id="login-credential"
                  name={isDriver ? 'trip_code' : 'password'}
                  type="password"
                  autoComplete={isDriver ? 'off' : 'current-password'}
                  value={credential}
                  onChange={(e) => setCredential(e.target.value)}
                  maxLength={isDriver ? 32 : 512}
                  spellCheck={false}
                  className="w-full rounded-lg border border-[#202C39] bg-[#111923] py-2 pl-9 pr-3 font-mono-tech text-xs text-[#F1F5F9] placeholder:text-[#64748B] focus:border-[#00C8F5] focus:outline-none"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={loading}
              className="w-full rounded-lg bg-[#C6F64E] py-2.5 text-xs font-semibold text-[#080D14] transition hover:bg-[#C6F64E]/90 disabled:opacity-50"
            >
              {loading ? 'Opening...' : isDriver ? 'Open assigned trip' : 'Sign in'}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
