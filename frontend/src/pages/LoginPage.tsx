import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { KeyRound, ShieldCheck, Truck, User, UserCheck } from 'lucide-react';
import { toast } from 'sonner';
import { ApiError, api } from '@/lib/api';
import { formatIndianVehicleReg } from '@/lib/utils';
import { useAuthStore } from '@/store/authStore';
import { HaulOwlLogo } from '@/components/shared/HaulOwlLogo';
import type { StaffRole } from '@/types/haulowl';

export function LoginPage() {
  const navigate = useNavigate();
  const { setSession } = useAuthStore();
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [role, setRole] = useState<StaffRole | 'driver'>('dispatcher');
  const [name, setName] = useState('');
  const [username, setUsername] = useState('');
  const [credential, setCredential] = useState('');
  const [vehicleId, setVehicleId] = useState('');
  const [loading, setLoading] = useState(false);
  const isDriver = role === 'driver';
  const isRegister = mode === 'register';
  const showVehicleTripCode = isDriver && !isRegister;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (showVehicleTripCode) {
      if (!credential.trim() || !vehicleId.trim()) {
        toast.error('Enter your vehicle ID and trip code.');
        return;
      }
    } else {
      if (isRegister && !name.trim()) {
        toast.error('Enter your full name.');
        return;
      }
      if (!username.trim() || !credential) {
        toast.error('Enter your username and password.');
        return;
      }
      if (isRegister && !/^[a-zA-Z0-9_.-]{3,64}$/.test(username.trim())) {
        toast.error('Username must be 3–64 characters (letters, numbers, dots, hyphens, or underscores).');
        return;
      }
      if (isRegister && credential.length < 8) {
        toast.error('Password must be at least 8 characters.');
        return;
      }
    }

    setLoading(true);
    try {
      if (isRegister) {
        if (role === 'driver') {
          const formattedTruck = formatIndianVehicleReg(vehicleId);
          if (formattedTruck.length < 4) {
            toast.error('Enter a valid truck number (e.g. TN-66-AX-4307).');
            setLoading(false);
            return;
          }
          await api.registerDriver({
            name: name.trim(),
            username: username.trim(),
            password: credential,
            vehicle_id: formattedTruck,
          });
          toast.success(`Driver account created for ${formattedTruck}! Sign in on the HaulOwl Driver app.`);
          setMode('login');
          setCredential('');
          return;
        }
        const session = await api.registerStaff({
          role,
          name: name.trim(),
          username: username.trim(),
          password: credential,
        });
        setSession({
          token: session.token,
          role: session.role,
          vehicleId: session.vehicle_id,
          capabilities: session.capabilities,
          expiresAt: session.expires_at * 1000,
        });
        toast.success(`Registered ${role === 'dispatcher' ? 'dispatcher' : 'fleet operator'} account`);
        navigate('/', { replace: true });
        return;
      }

      if (role === 'driver') {
        const trip = await api.redeemTripCode(vehicleId.trim(), credential.trim());
        const session = await api.verifyAuth({ token: trip.token, role_hint: role, vehicle_id: trip.vehicle_id });
        setSession({ token: trip.token, role: session.role, vehicleId: session.vehicle_id, capabilities: session.capabilities });
      } else {
        const session = await api.loginStaff({ role, username: username.trim(), password: credential });
        setSession({
          token: session.token,
          role: session.role,
          vehicleId: session.vehicle_id,
          capabilities: session.capabilities,
          expiresAt: session.expires_at * 1000,
        });
      }
      navigate('/', { replace: true });
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        toast.error(err.detail || 'That username is already registered.');
      } else if (err instanceof ApiError && err.status === 401) {
        toast.error(isDriver ? 'Check the vehicle ID and trip code with your dispatcher.' : 'Check your username, password, and selected role.');
      } else if (err instanceof ApiError && err.detail) {
        toast.error(err.detail);
      } else {
        toast.error(isRegister ? 'Unable to register right now. Please try again.' : 'Unable to sign in right now. Please try again.');
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen w-full bg-[#080D14] text-[#F1F5F9] flex flex-col items-center justify-center p-4 sm:p-8 relative overflow-hidden">
      <div
        className="pointer-events-none absolute inset-0 opacity-20"
        style={{
          backgroundImage:
            'linear-gradient(to right, #202C39 1px, transparent 1px), linear-gradient(to bottom, #202C39 1px, transparent 1px)',
          backgroundSize: '36px 36px',
        }}
      />

      <div className="relative z-10 w-full max-w-md">
        <div className="mb-6 flex flex-col items-center text-center">
          <HaulOwlLogo />
          <p className="mt-2 text-xs text-[#94A3B8]">
            Manage your fleet, assign trips, and help drivers on the road.
          </p>
        </div>

        <div className="rounded-2xl border border-[#202C39] bg-[#0B111B]/95 p-6 sm:p-7 shadow-2xl">
          <div className="mb-5 grid grid-cols-2 gap-1.5 rounded-lg border border-[#202C39] bg-[#111923] p-1">
            <button
              type="button"
              disabled={loading}
              onClick={() => {
                setMode('login');
                setCredential('');
              }}
              className={`rounded-md py-2 text-xs font-semibold transition ${
                !isRegister
                  ? 'bg-[#00C8F5]/15 text-[#00C8F5] border border-[#00C8F5]/40'
                  : 'text-[#94A3B8] hover:text-[#F1F5F9]'
              }`}
            >
              Sign in
            </button>
            <button
              type="button"
              disabled={loading}
              onClick={() => {
                setMode('register');
                setCredential('');
              }}
              className={`rounded-md py-2 text-xs font-semibold transition ${
                isRegister
                  ? 'bg-[#C6F64E]/15 text-[#C6F64E] border border-[#C6F64E]/40'
                  : 'text-[#94A3B8] hover:text-[#F1F5F9]'
              }`}
            >
              Register
            </button>
          </div>

          <h2 className="font-display text-lg font-bold text-[#F1F5F9]">
            {isRegister ? 'Create HaulOwl account' : 'Sign in to HaulOwl'}
          </h2>
          <p className="mt-1 text-xs text-[#94A3B8]">
            {showVehicleTripCode
              ? 'Use the trip code shared by your dispatcher.'
              : isRegister
              ? 'Choose your role and register a new HaulOwl account.'
              : 'Choose your role and sign in with your HaulOwl account.'}
          </p>

          <form onSubmit={handleSubmit} className="mt-5 space-y-4">
            <fieldset>
              <legend className="mb-1.5 block font-mono-tech text-[11px] uppercase tracking-wider text-[#94A3B8]">
                Role
              </legend>
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    { id: 'dispatcher', label: 'Dispatcher', icon: ShieldCheck },
                    { id: 'driver', label: 'Driver', icon: Truck },
                    { id: 'fleet_operator', label: 'Fleet operator', icon: UserCheck },
                  ] as const
                ).map((r) => {
                  const Icon = r.icon;
                  const active = role === r.id;
                  return (
                    <button
                      key={r.id}
                      type="button"
                      disabled={loading}
                      aria-pressed={active}
                      onClick={() => {
                        if (active) return;
                        setRole(r.id);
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
            </fieldset>

            {isRegister && (
              <div>
                <label
                  htmlFor="register-name"
                  className="mb-1.5 block font-mono-tech text-[11px] uppercase tracking-wider text-[#94A3B8]"
                >
                  Full Name
                </label>
                <div className="relative">
                  <User className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                  <input
                    id="register-name"
                    name="name"
                    type="text"
                    autoComplete="name"
                    required
                    maxLength={100}
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="e.g. Kanwal Kishore"
                    className="w-full rounded-lg border border-[#202C39] bg-[#111923] py-2 pl-9 pr-3 text-xs text-[#F1F5F9] placeholder:text-[#64748B] focus:border-[#00C8F5] focus:outline-none"
                  />
                </div>
              </div>
            )}

            {isDriver && isRegister && (
              <div>
                <label
                  htmlFor="register-vehicle-id"
                  className="mb-1.5 block font-mono-tech text-[11px] uppercase tracking-wider text-[#94A3B8]"
                >
                  Truck Number (auto-formats to TN-66-AX-4307)
                </label>
                <div className="relative">
                  <Truck className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                  <input
                    id="register-vehicle-id"
                    name="vehicle_id"
                    type="text"
                    required
                    maxLength={24}
                    value={vehicleId}
                    onChange={(e) => setVehicleId(formatIndianVehicleReg(e.target.value))}
                    placeholder="e.g. TN-66-AX-4307"
                    className="w-full rounded-lg border border-[#202C39] bg-[#111923] py-2 pl-9 pr-3 font-mono-tech text-xs text-[#F1F5F9] placeholder:text-[#64748B] focus:border-[#00C8F5] focus:outline-none"
                  />
                </div>
              </div>
            )}

            {showVehicleTripCode ? (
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
                  required
                  className="w-full rounded-lg border border-[#202C39] bg-[#111923] px-3 py-2 font-mono-tech text-xs text-[#F1F5F9] placeholder:text-[#64748B] focus:border-[#00C8F5] focus:outline-none"
                />
              </div>
            ) : (
              <div>
                <label
                  htmlFor="login-username"
                  className="mb-1.5 block font-mono-tech text-[11px] uppercase tracking-wider text-[#94A3B8]"
                >
                  Username
                </label>
                <input
                  id="login-username"
                  name="username"
                  type="text"
                  autoComplete="username"
                  autoCapitalize="none"
                  spellCheck={false}
                  required
                  maxLength={128}
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder={isRegister ? 'At least 3 characters' : undefined}
                  className="w-full rounded-lg border border-[#202C39] bg-[#111923] px-3 py-2 font-mono-tech text-xs text-[#F1F5F9] placeholder:text-[#64748B] focus:border-[#00C8F5] focus:outline-none"
                />
              </div>
            )}

            <div>
              <label
                htmlFor="login-credential"
                className="mb-1.5 block font-mono-tech text-[11px] uppercase tracking-wider text-[#94A3B8]"
              >
                {showVehicleTripCode ? 'Trip code' : 'Password'}
              </label>
              <div className="relative">
                <KeyRound className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                <input
                  id="login-credential"
                  name={showVehicleTripCode ? 'trip_code' : 'password'}
                  type="password"
                  autoComplete={showVehicleTripCode ? 'off' : isRegister ? 'new-password' : 'current-password'}
                  value={credential}
                  onChange={(e) => setCredential(e.target.value)}
                  placeholder={isRegister ? 'At least 8 characters' : undefined}
                  maxLength={showVehicleTripCode ? 32 : 512}
                  spellCheck={false}
                  required
                  className="w-full rounded-lg border border-[#202C39] bg-[#111923] py-2 pl-9 pr-3 font-mono-tech text-xs text-[#F1F5F9] placeholder:text-[#64748B] focus:border-[#00C8F5] focus:outline-none"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={loading}
              className="w-full rounded-lg bg-[#C6F64E] py-2.5 text-xs font-semibold text-[#080D14] transition hover:bg-[#C6F64E]/90 disabled:opacity-50"
            >
              {loading
                ? isRegister
                  ? 'Creating account…'
                  : showVehicleTripCode
                  ? 'Opening trip…'
                  : 'Signing in…'
                : isRegister
                ? 'Create account'
                : showVehicleTripCode
                ? 'Open assigned trip'
                : 'Sign in'}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
