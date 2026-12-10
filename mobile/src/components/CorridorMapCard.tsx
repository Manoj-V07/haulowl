import React, { useMemo } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import Svg, { Circle, Line, Polygon, Polyline } from 'react-native-svg';
import { COLORS } from '../theme';
import type { GeoLocation, SafetyHazard, Waypoint } from '../types/haulowl';

interface Props {
  polyline?: GeoLocation[] | null;
  truckLocation?: GeoLocation | null;
  waypoints?: Waypoint[];
  hazards?: SafetyHazard[];
  height?: number;
}

export function CorridorMapCard({
  polyline,
  truckLocation,
  waypoints = [],
  hazards = [],
  height = 190,
}: Props) {
  const width = 340;
  const pad = 22;

  const projection = useMemo(() => {
    const allPoints: GeoLocation[] = [
      ...(polyline ?? []),
      ...(truckLocation ? [truckLocation] : []),
      ...waypoints.map((w) => w.location),
      ...hazards.filter((h) => h.point).map((h) => h.point as GeoLocation),
    ];

    if (allPoints.length === 0) {
      return null;
    }

    let minLat = allPoints[0].latitude;
    let maxLat = allPoints[0].latitude;
    let minLng = allPoints[0].longitude;
    let maxLng = allPoints[0].longitude;

    for (const p of allPoints) {
      if (p.latitude < minLat) minLat = p.latitude;
      if (p.latitude > maxLat) maxLat = p.latitude;
      if (p.longitude < minLng) minLng = p.longitude;
      if (p.longitude > maxLng) maxLng = p.longitude;
    }

    const latSpan = Math.max(0.02, maxLat - minLat);
    const lngSpan = Math.max(0.02, maxLng - minLng);

    const project = (pt: GeoLocation) => {
      const x = pad + ((pt.longitude - minLng) / lngSpan) * (width - pad * 2);
      const y = height - pad - ((pt.latitude - minLat) / latSpan) * (height - pad * 2);
      return { x, y };
    };

    const routePts = (polyline ?? []).map(project);
    const routeString = routePts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
    const originPt = routePts[0] ?? null;
    const destPt = routePts.length > 1 ? routePts[routePts.length - 1] : null;
    const truckPt = truckLocation ? project(truckLocation) : null;
    const stopPts = waypoints.map((w) => ({ ...w, pt: project(w.location) }));
    const hazardPts = hazards
      .filter((h) => h.point)
      .map((h) => ({ ...h, pt: project(h.point as GeoLocation) }));

    return { routeString, originPt, destPt, truckPt, stopPts, hazardPts };
  }, [polyline, truckLocation, waypoints, hazards, height]);

  return (
    <View style={styles.container}>
      <View style={styles.header}>
        <Text style={styles.title}>CORRIDOR RADAR</Text>
        <View style={styles.legendRow}>
          <View style={styles.legendItem}>
            <View style={[styles.dot, { backgroundColor: COLORS.cyan }]} />
            <Text style={styles.legendText}>Origin</Text>
          </View>
          <View style={styles.legendItem}>
            <View style={[styles.dot, { backgroundColor: COLORS.lime }]} />
            <Text style={styles.legendText}>Dest</Text>
          </View>
          <View style={styles.legendItem}>
            <View style={[styles.dot, { backgroundColor: '#FFFFFF' }]} />
            <Text style={styles.legendText}>Truck</Text>
          </View>
        </View>
      </View>

      {projection ? (
        <Svg width="100%" height={height} viewBox={`0 0 ${width} ${height}`}>
          {/* Subtle grid */}
          {[0.25, 0.5, 0.75].map((r) => (
            <Line
              key={`h-${r}`}
              x1={0}
              y1={height * r}
              x2={width}
              y2={height * r}
              stroke={COLORS.border}
              strokeWidth={1}
              strokeDasharray="4,4"
            />
          ))}
          {[0.25, 0.5, 0.75].map((r) => (
            <Line
              key={`v-${r}`}
              x1={width * r}
              y1={0}
              x2={width * r}
              y2={height}
              stroke={COLORS.border}
              strokeWidth={1}
              strokeDasharray="4,4"
            />
          ))}

          {projection.routeString ? (
            <Polyline
              points={projection.routeString}
              fill="none"
              stroke={COLORS.cyan}
              strokeWidth={3}
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          ) : null}

          {projection.hazardPts.map((h) => (
            <Polygon
              key={h.hazard_id}
              points={`${h.pt.x},${h.pt.y - 6} ${h.pt.x - 5},${h.pt.y + 4} ${h.pt.x + 5},${h.pt.y + 4}`}
              fill={COLORS.red}
              stroke="#080D14"
              strokeWidth={1}
            />
          ))}

          {projection.stopPts.map((s) => (
            <Circle
              key={s.poi_id}
              cx={s.pt.x}
              cy={s.pt.y}
              r={5}
              fill={COLORS.amber}
              stroke="#080D14"
              strokeWidth={1.5}
            />
          ))}

          {projection.originPt && (
            <Circle
              cx={projection.originPt.x}
              cy={projection.originPt.y}
              r={5.5}
              fill={COLORS.cyan}
              stroke="#080D14"
              strokeWidth={1.5}
            />
          )}

          {projection.destPt && (
            <Circle
              cx={projection.destPt.x}
              cy={projection.destPt.y}
              r={5.5}
              fill={COLORS.lime}
              stroke="#080D14"
              strokeWidth={1.5}
            />
          )}

          {projection.truckPt && (
            <>
              <Circle
                cx={projection.truckPt.x}
                cy={projection.truckPt.y}
                r={10}
                fill="rgba(0, 200, 245, 0.25)"
              />
              <Circle
                cx={projection.truckPt.x}
                cy={projection.truckPt.y}
                r={5.5}
                fill="#FFFFFF"
                stroke={COLORS.cyan}
                strokeWidth={2}
              />
            </>
          )}
        </Svg>
      ) : (
        <View style={[styles.empty, { height }]}>
          <Text style={styles.emptyText}>No GPS or assigned corridor polyline yet</Text>
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    backgroundColor: COLORS.bgElevated,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: COLORS.border,
    overflow: 'hidden',
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
  },
  title: {
    color: COLORS.textMuted,
    fontSize: 10,
    fontWeight: '700',
    letterSpacing: 1,
  },
  legendRow: {
    flexDirection: 'row',
    gap: 10,
  },
  legendItem: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
  },
  dot: {
    width: 7,
    height: 7,
    borderRadius: 4,
  },
  legendText: {
    color: COLORS.textDim,
    fontSize: 10,
  },
  empty: {
    alignItems: 'center',
    justifyContent: 'center',
    padding: 16,
  },
  emptyText: {
    color: COLORS.textDim,
    fontSize: 12,
  },
});
