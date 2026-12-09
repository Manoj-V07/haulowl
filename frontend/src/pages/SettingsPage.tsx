import { useQuery } from '@tanstack/react-query';
import { Globe, Settings as SettingsIcon, Shield, Volume2 } from 'lucide-react';
import { api } from '@/lib/api';
import { useAuthStore } from '@/store/authStore';

export function SettingsPage() {
  const {
    role,
    vehicleId,
    preferredLanguage,
    distanceUnit,
    speedUnit,
    voiceAlertsEnabled,
    setPreferences,
  } = useAuthStore();

  const policiesQuery = useQuery({
    queryKey: ['policies'],
    queryFn: api.getPolicies,
    enabled: role === 'dispatcher',
  });

  return (
    <div className="space-y-4 max-w-4xl">
      <div>
        <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
          Platform Settings &amp; Operational Policies
        </h1>
        <p className="text-xs text-[#94A3B8]">
          Account preferences, co-pilot language &amp; audio settings, and active backend policy thresholds.
        </p>
      </div>

      {/* Display & Co-Pilot Preferences */}
      <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4 space-y-4">
        <div className="flex items-center gap-2 border-b border-[#202C39] pb-2.5">
          <SettingsIcon className="h-4 w-4 text-[#00C8F5]" />
          <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
            Interface &amp; Driver Co-Pilot Preferences
          </h2>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
          <div>
            <label className="mb-1.5 flex items-center gap-1.5 font-mono-tech text-[10px] uppercase text-[#94A3B8]">
              <Globe className="h-3.5 w-3.5 text-[#C6F64E]" />
              Preferred Voice &amp; Card Language
            </label>
            <select
              value={preferredLanguage}
              onChange={(e) => setPreferences({ preferredLanguage: e.target.value as 'ta' | 'en' })}
              className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 text-[#F1F5F9]"
            >
              <option value="ta">Tamil (தமிழ் / ta)</option>
              <option value="en">English (en)</option>
            </select>
          </div>

          <div>
            <label className="mb-1.5 block font-mono-tech text-[10px] uppercase text-[#94A3B8]">
              Distance &amp; Speed Display
            </label>
            <select
              value={distanceUnit}
              onChange={(e) =>
                setPreferences({
                  distanceUnit: e.target.value as 'km' | 'mi',
                  speedUnit: e.target.value === 'mi' ? 'mph' : 'kmh',
                })
              }
              className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 text-[#F1F5F9]"
            >
              <option value="km">Metric (km, km/h, °C)</option>
              <option value="mi">Imperial (mi, mph)</option>
            </select>
          </div>
        </div>

        <label className="flex cursor-pointer items-center gap-2.5 text-xs text-[#F1F5F9]">
          <input
            type="checkbox"
            checked={voiceAlertsEnabled}
            onChange={(e) => setPreferences({ voiceAlertsEnabled: e.target.checked })}
            className="accent-[#00C8F5]"
          />
          <Volume2 className="h-4 w-4 text-[#00C8F5]" />
          Enable spoken Tamil/English alerts via eSpeak NG audio endpoint when available
        </label>
      </div>

      {/* Session & Access Scope */}
      <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4 space-y-2">
        <div className="flex items-center gap-2">
          <Shield className="h-4 w-4 text-[#22C55E]" />
          <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
            Authenticated Session Scope
          </h2>
        </div>
        <div className="grid grid-cols-2 gap-3 rounded-lg border border-[#202C39] bg-[#0B111B] p-3 font-mono-tech text-xs">
          <div>
            <span className="text-[#64748B]">ROLE: </span>
            <span className="text-[#00C8F5] uppercase">{role}</span>
          </div>
          <div>
            <span className="text-[#64748B]">VEHICLE SCOPE: </span>
            <span className="text-[#F1F5F9]">{vehicleId ?? 'All Fleet Vehicles'}</span>
          </div>
        </div>
      </div>

      {/* Dispatcher-Only Policy Configuration Readout */}
      {role === 'dispatcher' && policiesQuery.data && (
        <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4 space-y-3">
          <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
            Active Server Policy Configuration (Read-Only)
          </h2>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            {Object.entries(policiesQuery.data).map(([name, obj]) => (
              <div
                key={name}
                className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3 font-mono-tech text-[10px]"
              >
                <p className="mb-1.5 font-bold uppercase text-[#A78BFA]">{name} Policy</p>
                <div className="space-y-1 max-h-48 overflow-y-auto">
                  {Object.entries(obj).map(([k, v]) => (
                    <div key={k} className="flex justify-between gap-2">
                      <span className="text-[#64748B] truncate">{k}</span>
                      <span className="text-[#F1F5F9] shrink-0">{JSON.stringify(v)}</span>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
