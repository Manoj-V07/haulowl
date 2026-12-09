import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  createColumnHelper,
  flexRender,
  getCoreRowModel,
  getSortedRowModel,
  type SortingState,
  useReactTable,
} from '@tanstack/react-table';
import { ArrowUpDown, Search, Truck } from 'lucide-react';
import { api } from '@/lib/api';
import { useAuthStore } from '@/store/authStore';
import {
  FreshnessBadge,
  SimulatedBadge,
} from '@/components/shared/StatusBadges';
import { EmptyState, ErrorState, LoadingSkeleton } from '@/components/shared/States';
import { VehicleDigitalTwinPage } from '@/pages/VehicleDigitalTwinPage';
import type { VehicleOverview } from '@/types/haulowl';

const columnHelper = createColumnHelper<VehicleOverview>();

export function VehiclesPage() {
  const { role } = useAuthStore();
  const [search, setSearch] = useState('');
  const [sorting, setSorting] = useState<SortingState>([]);

  // Drivers see their own vehicle's digital twin directly
  if (role === 'driver') {
    return <VehicleDigitalTwinPage />;
  }

  const vehiclesQuery = useQuery({
    queryKey: ['vehicles'],
    queryFn: api.getVehicles,
    refetchInterval: 10000,
  });

  const filtered = useMemo(() => {
    const list = vehiclesQuery.data ?? [];
    if (!search.trim()) return list;
    const q = search.trim().toLowerCase();
    return list.filter(
      (v) =>
        v.profile.vehicle_id.toLowerCase().includes(q) ||
        v.profile.body_type.toLowerCase().includes(q) ||
        v.profile.powertrain.toLowerCase().includes(q) ||
        v.profile.cargo.description.toLowerCase().includes(q)
    );
  }, [vehiclesQuery.data, search]);

  const columns = useMemo(
    () => [
      columnHelper.accessor((row) => row.profile.vehicle_id, {
        id: 'vehicle_id',
        header: 'Vehicle ID',
        cell: (info) => {
          const v = info.row.original;
          return (
            <div className="flex items-center gap-2">
              <Link
                to={`/vehicles/${encodeURIComponent(v.profile.vehicle_id)}`}
                className="font-mono-tech font-semibold text-[#00C8F5] hover:underline"
              >
                {v.profile.vehicle_id}
              </Link>
              {v.simulated && <SimulatedBadge />}
            </div>
          );
        },
      }),
      columnHelper.accessor((row) => `${row.profile.body_type} ${row.profile.powertrain}`, {
        id: 'config',
        header: 'Configuration',
        cell: (info) => {
          const p = info.row.original.profile;
          return (
            <div>
              <p className="font-medium text-[#F1F5F9]">
                {p.body_type.replace('_', ' ')} · {p.powertrain}
              </p>
              <p className="font-mono-tech text-[10px] text-[#64748B]">
                {(p.dimensions_weight.loaded_gvw_kg / 1000).toFixed(1)}t GVW ·{' '}
                {p.dimensions_weight.axle_count} axles
              </p>
            </div>
          );
        },
      }),
      columnHelper.accessor((row) => row.profile.cargo.description, {
        id: 'cargo',
        header: 'Cargo & Policy',
        cell: (info) => {
          const p = info.row.original.profile;
          return (
            <div>
              <p className="text-[#F1F5F9]">{p.cargo.description}</p>
              <p className="font-mono-tech text-[10px] text-[#64748B]">
                {p.cargo.category}
                {p.cargo.max_temp_c != null ? ` · ≤${p.cargo.max_temp_c}°C` : ''}
              </p>
            </div>
          );
        },
      }),
      columnHelper.accessor((row) => row.telemetry?.last_tick ?? '', {
        id: 'telemetry',
        header: 'Telemetry Freshness',
        cell: (info) => <FreshnessBadge observedAt={info.row.original.telemetry?.last_tick} />,
      }),
      columnHelper.accessor((row) => row.open_incidents.length, {
        id: 'incidents',
        header: 'Open Cases',
        cell: (info) => {
          const count = info.getValue();
          return (
            <span
              className={`font-mono-tech font-semibold ${
                count > 0 ? 'text-[#EF4444]' : 'text-[#22C55E]'
              }`}
            >
              {count > 0 ? `${count} Open` : 'Nominal'}
            </span>
          );
        },
      }),
      columnHelper.display({
        id: 'actions',
        header: '',
        cell: (info) => (
          <div className="flex justify-end gap-2">
            <Link
              to={`/vehicles/${encodeURIComponent(info.row.original.profile.vehicle_id)}`}
              className="rounded border border-[#202C39] bg-[#16212D] px-2.5 py-1 text-[11px] font-medium text-[#F1F5F9] hover:border-[#00C8F5]/50"
            >
              Digital Twin
            </Link>
          </div>
        ),
      }),
    ],
    []
  );

  const table = useReactTable({
    data: filtered,
    columns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  if (vehiclesQuery.isLoading) return <LoadingSkeleton rows={5} />;
  if (vehiclesQuery.error) {
    return (
      <ErrorState
        title="Unable to load vehicles"
        error={vehiclesQuery.error}
        onRetry={() => vehiclesQuery.refetch()}
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-bold text-[#F1F5F9]">Fleet Vehicles</h1>
          <p className="text-xs text-[#94A3B8]">
            Registered vehicle shipment profiles, physical constraints, and live diagnostic twins.
          </p>
        </div>

        <div className="relative w-72">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#64748B]" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search registration, powertrain..."
            className="w-full rounded-lg border border-[#202C39] bg-[#111923] py-1.5 pl-8 pr-3 text-xs text-[#F1F5F9] placeholder:text-[#64748B]"
          />
        </div>
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          title="No registered vehicles"
          description="Use Trips & Dispatch to register a VehicleShipmentProfile or run the simulation."
        />
      ) : (
        <div className="overflow-x-auto rounded-[10px] border border-[#202C39] bg-[#111923]">
          <table className="w-full text-left text-xs">
            <thead>
              {table.getHeaderGroups().map((hg) => (
                <tr
                  key={hg.id}
                  className="border-b border-[#202C39] bg-[#0B111B] font-mono-tech text-[10px] uppercase tracking-wider text-[#64748B]"
                >
                  {hg.headers.map((header) => (
                    <th
                      key={header.id}
                      onClick={header.column.getToggleSortingHandler()}
                      className="cursor-pointer px-4 py-3 select-none"
                    >
                      <span className="inline-flex items-center gap-1">
                        {flexRender(header.column.columnDef.header, header.getContext())}
                        {header.column.getCanSort() && <ArrowUpDown className="h-3 w-3" />}
                      </span>
                    </th>
                  ))}
                </tr>
              ))}
            </thead>
            <tbody className="divide-y divide-[#202C39]">
              {table.getRowModel().rows.map((row) => (
                <tr key={row.id} className="hover:bg-[#16212D]/60">
                  {row.getVisibleCells().map((cell) => (
                    <td key={cell.id} className="px-4 py-3">
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
