import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from '@xyflow/react';
import { AlertCircle, Bot, CheckCircle2, Clock, Cpu, Zap } from 'lucide-react';
import { api } from '@/lib/api';
import { cn, formatRelativeTime, formatTimestamp } from '@/lib/utils';
import { ErrorState, LoadingSkeleton } from '@/components/shared/States';
import type { AgentNodeStat } from '@/types/haulowl';

interface AgentNodeData extends Record<string, unknown> {
  agent: AgentNodeStat;
  selected: boolean;
  highlighted: boolean;
}

function AgentFlowNode({ data }: NodeProps<Node<AgentNodeData>>) {
  const { agent, selected, highlighted } = data;
  const isLoopA = agent.loop === 'Loop A';
  const hasFailures = agent.failures > 0;
  const active = agent.invocations > 0;

  return (
    <div
      className={cn(
        'w-56 rounded-[10px] border bg-[#111923] p-3 shadow-xl transition',
        selected
          ? 'border-[#C6F64E] ring-2 ring-[#C6F64E]/30'
          : highlighted
          ? 'border-[#A78BFA] ring-1 ring-[#A78BFA]/40'
          : 'border-[#202C39] hover:border-[#00C8F5]/50'
      )}
    >
      <Handle type="target" position={Position.Left} className="!bg-[#00C8F5] !w-2 !h-2 !border-0" />
      <div className="flex items-center justify-between gap-1">
        <span
          className={cn(
            'rounded px-1.5 py-0.5 font-mono-tech text-[9px] font-semibold uppercase',
            isLoopA ? 'bg-[#A78BFA]/15 text-[#A78BFA]' : 'bg-[#00C8F5]/15 text-[#00C8F5]'
          )}
        >
          {agent.loop} · A{agent.number}
        </span>
        <span
          className={cn(
            'inline-flex items-center gap-1 font-mono-tech text-[10px]',
            hasFailures ? 'text-[#EF4444]' : active ? 'text-[#22C55E]' : 'text-[#64748B]'
          )}
        >
          <span
            className={cn(
              'h-1.5 w-1.5 rounded-full',
              hasFailures ? 'bg-[#EF4444]' : active ? 'bg-[#22C55E]' : 'bg-[#64748B]'
            )}
          />
          {hasFailures ? 'ERR' : active ? 'ACTIVE' : 'IDLE'}
        </span>
      </div>

      <p className="mt-1.5 font-display text-xs font-bold text-[#F1F5F9]">{agent.name}</p>
      <p className="mt-0.5 line-clamp-2 text-[10px] text-[#94A3B8]">{agent.role}</p>

      <div className="mt-2 flex items-center justify-between border-t border-[#202C39] pt-1.5 font-mono-tech text-[10px] text-[#64748B]">
        <span>{agent.invocations} calls</span>
        <span>{agent.avg_duration_ms != null ? `${agent.avg_duration_ms} ms` : '—'}</span>
      </div>
      <Handle type="source" position={Position.Right} className="!bg-[#C6F64E] !w-2 !h-2 !border-0" />
    </div>
  );
}

const NODE_TYPES = { agentNode: AgentFlowNode };

const INITIAL_POSITIONS: Record<string, { x: number; y: number }> = {
  'agent-1': { x: 20, y: 40 },
  'agent-2': { x: 360, y: 40 },
  'agent-3': { x: 700, y: 40 },
  'agent-4': { x: 1040, y: 40 },
  'agent-5': { x: 1380, y: 40 },
  'agent-6': { x: 20, y: 280 },
  'agent-7': { x: 420, y: 280 },
  'agent-9': { x: 420, y: 470 },
  'agent-8': { x: 880, y: 330 },
};

export function AgentCommandPage() {
  const [selectedAgentId, setSelectedAgentId] = useState<string>('agent-1');
  const [selectedIncidentFilter, setSelectedIncidentFilter] = useState<string>('ALL');

  const agentsQuery = useQuery({
    queryKey: ['agents'],
    queryFn: api.getAgents,
    refetchInterval: 6000,
  });

  const incidentsQuery = useQuery({
    queryKey: ['incidents'],
    queryFn: () => api.getIncidents({ include_closed: true }),
    refetchInterval: 15000,
  });

  const data = agentsQuery.data;

  const participatingAgents = useMemo(() => {
    if (selectedIncidentFilter === 'ALL' || !data) return new Set<string>();
    const eventsForInc = data.events.filter((e) => e.incident_id === selectedIncidentFilter);
    const set = new Set<string>();
    data.agents.forEach((a) => {
      const hit = eventsForInc.some(
        (ev) => a.emits.includes(ev.event_type) || a.subscriptions.includes(ev.event_type)
      );
      if (hit) set.add(a.id);
    });
    return set;
  }, [selectedIncidentFilter, data]);

  const flowNodes: Node<AgentNodeData>[] = useMemo(() => {
    if (!data) return [];
    return data.agents.map((agent) => ({
      id: agent.id,
      type: 'agentNode',
      position: INITIAL_POSITIONS[agent.id] ?? { x: 0, y: 0 },
      data: {
        agent,
        selected: agent.id === selectedAgentId,
        highlighted: participatingAgents.has(agent.id),
      },
    }));
  }, [data, selectedAgentId, participatingAgents]);

  const flowEdges: Edge[] = useMemo(() => {
    if (!data) return [];
    return data.edges.map((edge) => {
      const isCrossLoop = edge.target === 'agent-2' && ['agent-6', 'agent-8', 'agent-9'].includes(edge.source);
      const color = isCrossLoop ? '#F59E0B' : edge.source === 'agent-5' ? '#EF4444' : '#3975FF';
      return {
        id: edge.id,
        source: edge.source,
        target: edge.target,
        label: edge.label,
        animated: participatingAgents.has(edge.source) || selectedAgentId === edge.source,
        style: { stroke: color, strokeWidth: 1.75 },
        labelStyle: { fill: '#94A3B8', fontSize: 10, fontFamily: 'JetBrains Mono, monospace' },
        labelBgStyle: { fill: '#0B111B', fillOpacity: 0.9 },
        markerEnd: { type: MarkerType.ArrowClosed, color },
      };
    });
  }, [data, participatingAgents, selectedAgentId]);

  const selectedAgent = useMemo(
    () => data?.agents.find((a) => a.id === selectedAgentId) ?? null,
    [data, selectedAgentId]
  );

  if (agentsQuery.isLoading) return <LoadingSkeleton rows={6} />;
  if (agentsQuery.error || !data) {
    return (
      <ErrorState
        title="Unable to load AI Agent Orchestration Centre"
        error={agentsQuery.error}
        onRetry={() => agentsQuery.refetch()}
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-bold text-[#F1F5F9]">
            AI Agent Command Centre
          </h1>
          <p className="text-xs text-[#94A3B8]">
            Live 9-agent Loop A &amp; Loop B collaboration graph, OpenTelemetry execution traces, and event bus handoffs.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <span className="font-mono-tech text-[11px] text-[#64748B]">Trace Incident:</span>
          <select
            value={selectedIncidentFilter}
            onChange={(e) => setSelectedIncidentFilter(e.target.value)}
            className="rounded-lg border border-[#202C39] bg-[#111923] px-2.5 py-1.5 font-mono-tech text-xs text-[#F1F5F9]"
          >
            <option value="ALL">All Fleet Activity</option>
            {(incidentsQuery.data ?? []).map((item) => (
              <option key={item.incident.incident_id} value={item.incident.incident_id}>
                {item.incident.incident_id} · {item.incident.vehicle_id}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Interactive React Flow Topology + Agent Inspector */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="xl:col-span-8 h-[520px] rounded-[10px] border border-[#202C39] bg-[#080D14] overflow-hidden">
          <ReactFlow
            nodes={flowNodes}
            edges={flowEdges}
            nodeTypes={NODE_TYPES}
            onNodeClick={(_, node) => setSelectedAgentId(node.id)}
            fitView
            fitViewOptions={{ padding: 0.18 }}
          >
            <Background color="#202C39" gap={22} size={1} />
            <Controls />
          </ReactFlow>
        </div>

        {/* Right: Selected Agent Detail Panel */}
        <aside className="xl:col-span-4 flex flex-col rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
          {selectedAgent ? (
            <div className="flex flex-col h-full">
              <div className="flex items-center justify-between border-b border-[#202C39] pb-3">
                <div>
                  <span className="font-mono-tech text-[10px] uppercase tracking-wider text-[#A78BFA]">
                    {selectedAgent.loop} · Agent {selectedAgent.number}
                  </span>
                  <h2 className="font-display text-base font-bold text-[#F1F5F9]">
                    {selectedAgent.name}
                  </h2>
                </div>
                <Bot className="h-5 w-5 text-[#A78BFA]" />
              </div>

              <p className="mt-2.5 text-xs leading-relaxed text-[#94A3B8]">
                {selectedAgent.role}
              </p>

              <div className="mt-3 grid grid-cols-3 gap-2 font-mono-tech text-xs">
                <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2">
                  <p className="text-[9px] text-[#64748B]">CALLS</p>
                  <p className="font-bold text-[#F1F5F9]">{selectedAgent.invocations}</p>
                </div>
                <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2">
                  <p className="text-[9px] text-[#64748B]">AVG LATENCY</p>
                  <p className="font-bold text-[#00C8F5]">
                    {selectedAgent.avg_duration_ms != null ? `${selectedAgent.avg_duration_ms}ms` : '—'}
                  </p>
                </div>
                <div className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2">
                  <p className="text-[9px] text-[#64748B]">FAILURES</p>
                  <p
                    className={`font-bold ${
                      selectedAgent.failures > 0 ? 'text-[#EF4444]' : 'text-[#22C55E]'
                    }`}
                  >
                    {selectedAgent.failures}
                  </p>
                </div>
              </div>

              <div className="mt-3 space-y-2 text-[11px]">
                <div>
                  <span className="font-mono-tech text-[10px] uppercase text-[#64748B]">
                    Subscribes To:
                  </span>
                  <div className="mt-1 flex flex-wrap gap-1">
                    {selectedAgent.subscriptions.map((s) => (
                      <span
                        key={s}
                        className="rounded border border-[#202C39] bg-[#0B111B] px-1.5 py-0.5 font-mono-tech text-[10px] text-[#94A3B8]"
                      >
                        {s}
                      </span>
                    ))}
                  </div>
                </div>
                <div>
                  <span className="font-mono-tech text-[10px] uppercase text-[#64748B]">
                    Observed Tool / Span Boundaries:
                  </span>
                  <div className="mt-1 flex flex-wrap gap-1">
                    {selectedAgent.operations.map((op) => (
                      <span
                        key={op}
                        className="rounded border border-[#A78BFA]/30 bg-[#A78BFA]/10 px-1.5 py-0.5 font-mono-tech text-[10px] text-[#A78BFA]"
                      >
                        {op}
                      </span>
                    ))}
                  </div>
                </div>
              </div>

              <div className="mt-4 flex-1 overflow-hidden flex flex-col">
                <p className="mb-1.5 font-mono-tech text-[10px] uppercase text-[#64748B]">
                  Recent Observable Executions
                </p>
                <div className="flex-1 overflow-y-auto space-y-1.5 max-h-52 pr-1">
                  {selectedAgent.recent_executions.length === 0 ? (
                    <p className="py-6 text-center text-xs text-[#64748B]">
                      No recorded journal spans for this agent yet.
                    </p>
                  ) : (
                    selectedAgent.recent_executions.map((ex, i) => (
                      <div
                        key={i}
                        className="rounded-lg border border-[#202C39] bg-[#0B111B] p-2 font-mono-tech text-[10px]"
                      >
                        <div className="flex items-center justify-between">
                          <span className="text-[#00C8F5]">{String(ex.operation)}</span>
                          <span
                            className={
                              ex.outcome === 'ok' ? 'text-[#22C55E]' : 'text-[#EF4444]'
                            }
                          >
                            {String(ex.outcome)} · {String(ex.duration_ms)}ms
                          </span>
                        </div>
                        <p className="mt-0.5 text-[#64748B]">
                          {formatTimestamp(String(ex.at))} · trace {String(ex.trace_id).slice(0, 12)}
                        </p>
                      </div>
                    ))
                  )}
                </div>
              </div>
            </div>
          ) : null}
        </aside>
      </div>

      {/* Bottom: Live Domain Event Feed & Dead-Letter Bus Failures */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <div className="lg:col-span-8 rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
          <div className="mb-2.5 flex items-center justify-between">
            <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
              Live Event Bus Execution Feed
            </h2>
            <span className="font-mono-tech text-[11px] text-[#64748B]">
              {data.events.length} recent events
            </span>
          </div>
          <div className="max-h-64 overflow-y-auto space-y-1.5 pr-1">
            {data.events
              .filter(
                (ev) =>
                  selectedIncidentFilter === 'ALL' || ev.incident_id === selectedIncidentFilter
              )
              .slice(0, 35)
              .map((ev) => (
                <div
                  key={ev.event_id}
                  className="flex items-center justify-between gap-3 rounded-lg border border-[#202C39] bg-[#0B111B] px-3 py-2 font-mono-tech text-[11px]"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <Zap className="h-3.5 w-3.5 shrink-0 text-[#A78BFA]" />
                    <span className="font-semibold text-[#F1F5F9]">{ev.event_type}</span>
                    {ev.vehicle_id && (
                      <span className="rounded bg-[#16212D] px-1.5 py-0.5 text-[10px] text-[#00C8F5]">
                        {ev.vehicle_id}
                      </span>
                    )}
                    {ev.incident_id && (
                      <span className="rounded bg-[#16212D] px-1.5 py-0.5 text-[10px] text-[#C6F64E]">
                        {ev.incident_id}
                      </span>
                    )}
                  </div>
                  <span className="shrink-0 text-[10px] text-[#64748B]">
                    {formatRelativeTime(ev.emitted_at)}
                  </span>
                </div>
              ))}
            {data.events.length === 0 && (
              <p className="py-6 text-center text-xs text-[#64748B]">
                No events published onto the bus yet.
              </p>
            )}
          </div>
        </div>

        <div className="lg:col-span-4 rounded-[10px] border border-[#202C39] bg-[#111923] p-4">
          <div className="mb-2.5 flex items-center justify-between">
            <h2 className="font-display text-sm font-semibold text-[#F1F5F9]">
              Handler Dead Letters
            </h2>
            <span className="font-mono-tech text-[11px] text-[#EF4444]">
              {data.dead_letters.length}
            </span>
          </div>
          {data.dead_letters.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-8 text-center">
              <CheckCircle2 className="h-6 w-6 text-[#22C55E] mb-1.5" />
              <p className="text-xs text-[#94A3B8]">Zero dead-letter handler failures</p>
            </div>
          ) : (
            <div className="space-y-2 max-h-64 overflow-y-auto">
              {data.dead_letters.map((dl, idx) => (
                <div
                  key={idx}
                  className="rounded-lg border border-[#EF4444]/35 bg-[#EF4444]/10 p-2.5 font-mono-tech text-[11px]"
                >
                  <div className="flex items-center gap-1.5 text-[#EF4444] font-semibold">
                    <AlertCircle className="h-3.5 w-3.5" />
                    <span>{dl.handler_name}</span>
                  </div>
                  <p className="mt-1 text-[10px] text-[#F1F5F9]">{dl.error}</p>
                  <p className="mt-1 text-[10px] text-[#64748B]">
                    {dl.event_type} · {formatTimestamp(dl.emitted_at)}
                  </p>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
