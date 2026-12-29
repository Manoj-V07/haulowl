import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Cloud, CloudOff, Database, Globe, RefreshCw, Settings as SettingsIcon, Volume2 } from 'lucide-react';
import { toast } from 'sonner';
import { api } from '@/lib/api';
import { useAuthStore } from '@/store/authStore';

export function SettingsPage() {
  const {
    role,
    preferredLanguage,
    distanceUnit,
    voiceAlertsEnabled,
    setPreferences,
  } = useAuthStore();
  const queryClient = useQueryClient();

  const storageQuery = useQuery({
    queryKey: ['dispatcher-storage-status'],
    queryFn: () => api.getStorageStatus(true),
    enabled: role === 'dispatcher',
    refetchInterval: 15000,
  });

  const syncMutation = useMutation({
    mutationFn: () => api.triggerSync(),
    onSuccess: (data) => {
      queryClient.setQueryData(['dispatcher-storage-status'], data.status);
      toast.success(
        `Sync complete: ${data.sync_result.synced} synced, ${data.sync_result.failed} deferred`
      );
    },
    onError: () => {
      toast.error('Unable to trigger synchronization right now');
    },
  });

  const storage = storageQuery.data;

  return (
    <div className="space-y-4 max-w-4xl">
      <div>
        <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
          Settings
        </h1>
        <p className="text-xs text-[#94A3B8]">
          Choose your language, units, voice alerts, and inspect storage synchronization health.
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

      {/* Database & Offline Synchronization Status (Dispatcher Only) */}
      {role === 'dispatcher' && (
        <div className="rounded-[10px] border border-[#202C39] bg-[#111923] p-4 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#202C39] pb-2.5">
            <div className="flex items-center gap-2">
              <Database className="h-4 w-4 text-[#00C8F5]" />
              <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
                Database &amp; Synchronization Status
              </h2>
            </div>

            {storage?.hybrid_sync_enabled && (
              <button
                type="button"
                onClick={() => syncMutation.mutate()}
                disabled={syncMutation.isPending}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#00C8F5]/40 bg-[#00C8F5]/10 px-3 py-1.5 text-xs font-medium text-[#00C8F5] hover:bg-[#00C8F5]/20 disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${syncMutation.isPending ? 'animate-spin' : ''}`} />
                {syncMutation.isPending ? 'Syncing...' : 'Sync Now'}
              </button>
            )}
          </div>

          {storageQuery.isLoading ? (
            <p className="text-xs text-[#94A3B8]">Checking storage and sync status...</p>
          ) : storageQuery.isError || !storage ? (
            <p className="text-xs text-rose-400">Unable to load storage status.</p>
          ) : (
            <div className="space-y-4 text-xs">
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
                  <div className="font-mono-tech text-[10px] uppercase text-[#94A3B8]">Storage Backend</div>
                  <div className="mt-1 font-semibold uppercase text-[#F1F5F9]">{storage.storage_backend}</div>
                </div>

                <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
                  <div className="font-mono-tech text-[10px] uppercase text-[#94A3B8]">MongoDB Atlas</div>
                  <div className="mt-1 flex items-center gap-1.5 font-semibold">
                    {storage.atlas_connected ? (
                      <>
                        <Cloud className="h-3.5 w-3.5 text-[#C6F64E]" />
                        <span className="text-[#C6F64E]">
                          Connected{storage.atlas_latency_ms !== null ? ` (${storage.atlas_latency_ms} ms)` : ''}
                        </span>
                      </>
                    ) : (
                      <>
                        <CloudOff className="h-3.5 w-3.5 text-amber-400" />
                        <span className="text-amber-400">
                          {storage.hybrid_sync_enabled ? 'Offline / Unreachable' : 'Not Configured'}
                        </span>
                      </>
                    )}
                  </div>
                </div>

                <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
                  <div className="font-mono-tech text-[10px] uppercase text-[#94A3B8]">Local SQLite</div>
                  <div className="mt-1 font-semibold uppercase text-[#F1F5F9]">{storage.sqlite_status}</div>
                </div>

                <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
                  <div className="font-mono-tech text-[10px] uppercase text-[#94A3B8]">Pending Sync Events</div>
                  <div className="mt-1 font-semibold text-[#F1F5F9]">{storage.pending_count}</div>
                </div>

                <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
                  <div className="font-mono-tech text-[10px] uppercase text-[#94A3B8]">Failed / Retrying</div>
                  <div className={`mt-1 font-semibold ${storage.failed_count > 0 ? 'text-amber-400' : 'text-[#F1F5F9]'}`}>
                    {storage.failed_count}
                  </div>
                </div>

                <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-3">
                  <div className="font-mono-tech text-[10px] uppercase text-[#94A3B8]">Last Successful Sync</div>
                  <div className="mt-1 truncate font-mono-tech text-[11px] text-[#F1F5F9]">
                    {storage.last_successful_sync
                      ? new Date(storage.last_successful_sync).toLocaleString()
                      : 'Never'}
                  </div>
                </div>
              </div>

              {storage.recent_errors.length > 0 && (
                <div className="space-y-1.5">
                  <div className="font-mono-tech text-[10px] uppercase text-amber-400">
                    Recent Sync Errors ({storage.recent_errors.length})
                  </div>
                  <div className="max-h-40 overflow-y-auto space-y-1.5 rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5">
                    {storage.recent_errors.map((err) => (
                      <div key={err.event_id} className="text-[11px] text-[#94A3B8]">
                        <span className="font-mono-tech text-[#F1F5F9]">
                          {err.entity_type}:{err.entity_id}
                        </span>{' '}
                        (attempt {err.attempts}) — {err.last_error}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {storage.recent_conflicts.length > 0 && (
                <div className="space-y-1.5">
                  <div className="font-mono-tech text-[10px] uppercase text-[#00C8F5]">
                    Recent Resolved Conflicts ({storage.conflict_count})
                  </div>
                  <div className="max-h-32 overflow-y-auto space-y-1 rounded-lg border border-[#202C39] bg-[#0B111B] p-2.5">
                    {storage.recent_conflicts.map((cnf) => (
                      <div key={cnf.conflict_id} className="text-[11px] text-[#94A3B8]">
                        <span className="font-mono-tech text-[#F1F5F9]">
                          {cnf.entity_type}:{cnf.entity_id}
                        </span>{' '}
                        → {cnf.resolution}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
