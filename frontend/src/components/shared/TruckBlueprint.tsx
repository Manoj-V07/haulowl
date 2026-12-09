import type { BodyType, Powertrain } from '@/types/haulowl';

interface TruckBlueprintProps {
  bodyType: BodyType;
  powertrain: Powertrain;
  hasThermalFault?: boolean;
  hasMechanicalFault?: boolean;
  hasEnergyRisk?: boolean;
  hasTamperAlarm?: boolean;
  className?: string;
}

/**
 * Maestro-inspired industrial wireframe schematic adapting dynamically
 * to truck body type, powertrain (Diesel vs BEV battery pack), and active fault zones.
 */
export function TruckBlueprint({
  bodyType,
  powertrain,
  hasThermalFault = false,
  hasMechanicalFault = false,
  hasEnergyRisk = false,
  hasTamperAlarm = false,
  className = '',
}: TruckBlueprintProps) {
  const isReefer = bodyType === 'REEFER';
  const isBEV = powertrain === 'BEV';
  const isFlatbed = bodyType === 'FLATBED' || bodyType === 'CONTAINER_CHASSIS';
  const isTanker = bodyType === 'TANKER';

  const strokePrimary = '#94A3B8';
  const strokeMuted = '#475569';

  return (
    <div
      className={`relative overflow-hidden rounded-lg border border-[#202C39] bg-[#0B111B] p-3 ${className}`}
      style={{
        backgroundImage:
          'radial-gradient(rgba(148, 163, 184, 0.12) 1px, transparent 1px)',
        backgroundSize: '14px 14px',
      }}
    >
      <div className="mb-1 flex items-center justify-between">
        <span className="font-mono-tech text-[10px] uppercase tracking-wider text-[#64748B]">
          {bodyType.replace('_', ' ')} · {powertrain}
        </span>
        <span className="font-mono-tech text-[10px] text-[#00C8F5]">
          DIGITAL SCHEMATIC
        </span>
      </div>

      <svg viewBox="0 0 360 135" className="w-full h-auto">
        {/* Ground baseline */}
        <line x1="12" y1="114" x2="348" y2="114" stroke="#202C39" strokeWidth="1" strokeDasharray="4 3" />

        {/* Cab outline (forward-control commercial truck) */}
        <path
          d="M 28 96 L 28 62 L 42 36 L 86 36 L 86 96 Z"
          fill="#111923"
          stroke={hasMechanicalFault ? '#EF4444' : strokePrimary}
          strokeWidth="1.5"
        />
        {/* Cab windshield & side window */}
        <path
          d="M 33 60 L 45 41 L 66 41 L 66 60 Z"
          fill="#080D14"
          stroke={strokeMuted}
          strokeWidth="1.1"
        />
        <rect x="70" y="42" width="11" height="17" fill="#080D14" stroke={strokeMuted} strokeWidth="1" />
        {/* Grille / bumper */}
        <rect x="24" y="84" width="10" height="14" rx="2" fill="#16212D" stroke={strokeMuted} strokeWidth="1" />

        {/* Chassis rail */}
        <rect x="30" y="96" width="295" height="6" fill="#16212D" stroke={strokeMuted} strokeWidth="1" />

        {/* Body configuration */}
        {isFlatbed ? (
          <g>
            <rect
              x="94"
              y="88"
              width="228"
              height="8"
              fill="#111923"
              stroke={strokePrimary}
              strokeWidth="1.4"
            />
            <rect
              x="110"
              y="52"
              width="190"
              height="36"
              fill="#111923"
              stroke={strokeMuted}
              strokeDasharray="5 3"
              strokeWidth="1.2"
            />
          </g>
        ) : isTanker ? (
          <g>
            <rect
              x="94"
              y="32"
              width="228"
              height="58"
              rx="26"
              fill="#111923"
              stroke={strokePrimary}
              strokeWidth="1.5"
            />
            <line x1="150" y1="34" x2="150" y2="88" stroke={strokeMuted} strokeWidth="1" />
            <line x1="210" y1="34" x2="210" y2="88" stroke={strokeMuted} strokeWidth="1" />
            <line x1="270" y1="34" x2="270" y2="88" stroke={strokeMuted} strokeWidth="1" />
          </g>
        ) : (
          <g>
            {/* Box / Reefer body */}
            <rect
              x="94"
              y="26"
              width="230"
              height="70"
              rx="2"
              fill="#111923"
              stroke={hasThermalFault ? '#F59E0B' : strokePrimary}
              strokeWidth="1.5"
            />
            {/* Structural ribs */}
            <line x1="140" y1="26" x2="140" y2="96" stroke="#202C39" strokeWidth="1" />
            <line x1="190" y1="26" x2="190" y2="96" stroke="#202C39" strokeWidth="1" />
            <line x1="240" y1="26" x2="240" y2="96" stroke="#202C39" strokeWidth="1" />
            <line x1="290" y1="26" x2="290" y2="96" stroke="#202C39" strokeWidth="1" />

            {/* Reefer evaporator / cooling unit on front bulkhead */}
            {isReefer && (
              <g>
                <rect
                  x="88"
                  y="30"
                  width="12"
                  height="26"
                  rx="2"
                  fill={hasThermalFault ? 'rgba(239,68,68,0.22)' : 'rgba(0,200,245,0.16)'}
                  stroke={hasThermalFault ? '#EF4444' : '#00C8F5'}
                  strokeWidth="1.4"
                />
                <text
                  x="208"
                  y="64"
                  textAnchor="middle"
                  fill={hasThermalFault ? '#EF4444' : '#00C8F5'}
                  fontSize="9"
                  fontFamily="JetBrains Mono, monospace"
                >
                  {hasThermalFault ? 'THERMAL FAULT' : 'REEFER COMPARTMENT'}
                </text>
              </g>
            )}

            {/* Rear cargo door seal indicator */}
            <rect
              x="320"
              y="34"
              width="5"
              height="56"
              fill={hasTamperAlarm ? '#EF4444' : '#22C55E'}
              opacity={hasTamperAlarm ? 0.9 : 0.45}
            />
          </g>
        )}

        {/* Powertrain subsystem highlight */}
        {isBEV ? (
          <g>
            <rect
              x="116"
              y="97"
              width="120"
              height="10"
              rx="2"
              fill={hasEnergyRisk ? 'rgba(239,68,68,0.25)' : 'rgba(198,246,78,0.18)'}
              stroke={hasEnergyRisk ? '#EF4444' : '#C6F64E'}
              strokeWidth="1.3"
            />
            <text
              x="176"
              y="105"
              textAnchor="middle"
              fill={hasEnergyRisk ? '#EF4444' : '#C6F64E'}
              fontSize="7"
              fontFamily="JetBrains Mono, monospace"
            >
              HV BATTERY PACK
            </text>
          </g>
        ) : (
          <g>
            {/* Diesel tank + engine block */}
            <rect
              x="104"
              y="97"
              width="46"
              height="9"
              rx="2"
              fill={hasEnergyRisk ? 'rgba(245,158,11,0.25)' : 'rgba(0,200,245,0.15)'}
              stroke={hasEnergyRisk ? '#F59E0B' : '#00C8F5'}
              strokeWidth="1.2"
            />
            <rect
              x="44"
              y="74"
              width="28"
              height="20"
              rx="2"
              fill={hasMechanicalFault ? 'rgba(239,68,68,0.28)' : 'rgba(57,117,255,0.14)'}
              stroke={hasMechanicalFault ? '#EF4444' : '#3975FF'}
              strokeWidth="1.2"
            />
          </g>
        )}

        {/* Wheels (Steer + Dual Drive/Rear) */}
        {[60, 266, 302].map((cx) => (
          <g key={cx}>
            <circle cx={cx} cy="108" r="13" fill="#080D14" stroke={strokePrimary} strokeWidth="2" />
            <circle cx={cx} cy="108" r="5.5" fill="#16212D" stroke={strokeMuted} strokeWidth="1.2" />
          </g>
        ))}

        {/* Sensor hotspots */}
        {hasMechanicalFault && (
          <circle cx="58" cy="84" r="5" fill="#EF4444" className="animate-ping" opacity="0.65" />
        )}
        {hasTamperAlarm && (
          <circle cx="322" cy="48" r="5" fill="#EF4444" className="animate-ping" opacity="0.65" />
        )}
      </svg>
    </div>
  );
}
