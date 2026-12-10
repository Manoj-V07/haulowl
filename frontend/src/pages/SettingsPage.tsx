import { Globe, Settings as SettingsIcon, Volume2 } from 'lucide-react';
import { useAuthStore } from '@/store/authStore';

export function SettingsPage() {
  const {
    preferredLanguage,
    distanceUnit,
    voiceAlertsEnabled,
    setPreferences,
  } = useAuthStore();

  return (
    <div className="space-y-4 max-w-4xl">
      <div>
        <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
          Settings
        </h1>
        <p className="text-xs text-[#94A3B8]">
          Choose your language, units, and voice alerts.
        </p>
      </div>

      {/* Display & Co-Pilot Preferences */}
      <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4 space-y-4">
        <div className="flex items-center gap-2 border-b border-[#202C39] pb-2.5">
          <SettingsIcon className="h-4 w-4 text-[#00C8F5]" />
          <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
            Preferences
          </h2>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
          <div>
            <label className="mb-1.5 flex items-center gap-1.5 font-mono-tech text-[10px] uppercase text-[#94A3B8]">
              <Globe className="h-3.5 w-3.5 text-[#C6F64E]" />
              Language
            </label>
            <select
              value={preferredLanguage}
              onChange={(e) => setPreferences({ preferredLanguage: e.target.value as 'ta' | 'en' })}
              className="w-full rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 text-[#F1F5F9]"
            >
              <option value="ta">Tamil</option>
              <option value="en">English</option>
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
          Enable spoken alerts
        </label>
      </div>

    </div>
  );
}
