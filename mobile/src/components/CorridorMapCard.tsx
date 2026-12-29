import React, { useMemo, useState } from 'react';
import { Image, Linking, StyleSheet, Text, View } from 'react-native';
import Svg, { Circle, Polygon, Polyline } from 'react-native-svg';
import { COLORS } from '../theme';
import type { GeoLocation, SafetyHazard, Waypoint } from '../types/haulowl';

interface Props {
  polyline?: GeoLocation[] | null;
  truckLocation?: GeoLocation | null;
  waypoints?: Waypoint[];
  hazards?: SafetyHazard[];
  height?: number;
}

// Normalized Web Mercator coordinates, shared by the tile layer and GPS overlays.
function worldPoint(point: GeoLocation) {
  const latitude = Math.max(-85.05112878, Math.min(85.05112878, point.latitude));
  const radians = latitude * Math.PI / 180;
  return {
    x: (point.longitude + 180) / 360,
    y: (1 - Math.asinh(Math.tan(radians)) / Math.PI) / 2,
  };
}

export function CorridorMapCard({
  polyline,
  truckLocation,
  waypoints = [],
  hazards = [],
  height = 190,
}: Props) {
  const [width, setWidth] = useState(0);
  const pad = 22;

  const projection = useMemo(() => {
    const allPoints: GeoLocation[] = [
      ...(polyline ?? []),
      ...(truckLocation ? [truckLocation] : []),
      ...waypoints.map((w) => w.location),
      ...hazards.filter((h) => h.point).map((h) => h.point as GeoLocation),
    ];

    if (allPoints.length === 0 || width <= pad * 2) {
      return null;
    }

    const worldPoints = allPoints.map(worldPoint);
    let { x: minX, y: minY } = worldPoints[0];
    let maxX = minX;
    let maxY = minY;
    for (const { x, y } of worldPoints) {
      minX = Math.min(minX, x);
      maxX = Math.max(maxX, x);
      minY = Math.min(minY, y);
      maxY = Math.max(maxY, y);
    }

    const scale = Math.min((width - 2 * pad) / (maxX - minX),
      (height - 2 * pad) / (maxY - minY));
    const zoom = Math.max(0, Math.min(16, Math.floor(Math.log2(scale / 256))));
    const tileCount = 2 ** zoom;
    const worldSize = tileCount * 256;
    const left = (minX + maxX) / 2 * worldSize - width / 2;
    const top = (minY + maxY) / 2 * worldSize - height / 2;
    const tiles = [];
    for (let y = Math.max(0, Math.floor(top / 256)); y < Math.min(tileCount, Math.ceil((top + height) / 256)); y++) {
      for (let x = Math.floor(left / 256); x < Math.ceil((left + width) / 256); x++) {
        const column = ((x % tileCount) + tileCount) % tileCount;
        tiles.push({
          key: `${zoom}/${x}/${y}`,
          uri: `https://basemaps.cartocdn.com/dark_all/${zoom}/${column}/${y}@2x.png`,
          left: x * 256 - left,
          top: y * 256 - top,
        });
      }
    }

    const project = (point: GeoLocation) => {
      const { x, y } = worldPoint(point);
      return { x: x * worldSize - left, y: y * worldSize - top };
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

    return { tiles, routeString, originPt, destPt, truckPt, stopPts, hazardPts };
  }, [polyline, truckLocation, waypoints, hazards, height, width]);

  return (
    <View style={styles.container}>
      <View style={styles.header}>
        <Text style={styles.title}>CORRIDOR MAP</Text>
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

      <View style={{ height, overflow: 'hidden' }} onLayout={(event) => setWidth(event.nativeEvent.layout.width)}>
        {projection ? (
          <>
            {projection.tiles.map((tile) => (
              <Image
                key={tile.key}
                source={{ uri: tile.uri }}
                accessible={false}
                fadeDuration={0}
                style={{ position: 'absolute', left: tile.left, top: tile.top, width: 256, height: 256 }}
              />
            ))}
            <Svg width={width} height={height}>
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
            <Text style={styles.credit}>
              <Text accessibilityRole="link" onPress={() => Linking.openURL('https://www.openstreetmap.org/copyright')}>{'\u00a9'} OpenStreetMap contributors</Text>
              {' \u00b7 '}
              <Text accessibilityRole="link" onPress={() => Linking.openURL('https://carto.com/attributions')}>{'\u00a9'} CARTO</Text>
            </Text>
          </>
        ) : (
          <View style={[styles.empty, { height }]}>
            <Text style={styles.emptyText}>No GPS or assigned corridor polyline yet</Text>
          </View>
        )}
      </View>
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
  credit: {
    position: 'absolute',
    bottom: 0,
    right: 0,
    paddingHorizontal: 4,
    color: '#FFFFFF',
    backgroundColor: '#111820',
    fontSize: 10,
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
