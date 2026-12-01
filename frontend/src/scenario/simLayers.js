// Builds GeoJSON for the two map overlays the simulator owns:
//   sim-network  — the backend's supply-chain graph (nodes + corridors)
//   sim-impact   — per-town severity + corridor utilisation after a run
import { SEVERITY_COLOR } from './severity.js';
import { townAt } from './playback.js';

export const EMPTY_FC = { type: 'FeatureCollection', features: [] };

export const NODE_COLOR = {
  farm: '#0ea5e9',
  import: '#0d9488',
  processing: '#f59e0b',
  storage: '#8b5cf6',
  demand: '#a855f7',
  energy: '#ef4444',
};

const NODE_RADIUS = {
  farm: 4,
  import: 6,
  processing: 5,
  storage: 6,
  demand: 7,
  energy: 5,
};

// ---------------------------------------------------------------- road paths
//
// A route with a real road path (`edge.segments`, from a dataset's
// route_geometry file) is drawn along the roads, one line per stretch of road,
// and its width follows the road class. Without one it is a straight line.

export const ROAD_CLASSES = [
  ['motorway', 'E-roads / motorways'],
  ['national', 'National roads'],
  ['regional', 'Regional roads'],
  ['county', 'County roads'],
  ['local', 'Local roads & streets'],
];

/** Stretches of a route: [{ road_class, road, coords }]. */
export function edgeSegments(edge) {
  if (edge?.segments?.length) return edge.segments;
  return [{ road_class: edge?.mode === 'rail' ? 'rail' : 'other', road: '', coords: edge?.coords ?? [] }];
}

/** Route id → its stretches, for joining run results (which carry only endpoints). */
export function segmentIndex(network) {
  const m = new Map();
  for (const e of network?.edges ?? []) if (e.segments?.length) m.set(e.id, e.segments);
  return m;
}

/** Line width in px at mid zoom; the map scales it with zoom. */
export const ROAD_WIDTH = [
  'match', ['get', 'road_class'],
  'motorway', 4.2,
  'national', 3.4,
  'regional', 2.6,
  'county', 1.9,
  'local', 1.4,
  'rail', 2,
  2, // straight-line routes without a road path
];

export const ROAD_COLOR = [
  'match', ['get', 'road_class'],
  'motorway', '#1e3a5f',
  'national', '#334155',
  'regional', '#475569',
  'county', '#64748b',
  'local', '#64748b',
  'rail', '#1e4e6e',
  '#475569',
];

function segmentFeatures(edge, segments, props) {
  return segments.map((sg, i) => ({
    type: 'Feature',
    properties: {
      ...props,
      id: edge.id,
      seq: i,
      road_class: sg.road_class,
      road: sg.road ?? '',
    },
    geometry: { type: 'LineString', coordinates: sg.coords },
  }));
}

export function networkToFeatures(network, scenario) {
  if (!network) return { nodesFC: EMPTY_FC, edgesFC: EMPTY_FC };
  const closed = new Set(scenario?.closedEdges ?? []);
  const offline = new Set(scenario?.offlineNodes ?? []);

  const edgesFC = {
    type: 'FeatureCollection',
    features: network.edges.flatMap((e) =>
      // onroad: a real road path; the basemap draws the road, so no line of our own
      segmentFeatures(e, edgeSegments(e), { mode: e.mode, closed: closed.has(e.id), onroad: !!e.segments?.length })
    ),
  };

  const nodesFC = {
    type: 'FeatureCollection',
    features: network.nodes.map((n) => ({
      type: 'Feature',
      properties: {
        id: n.id,
        type: n.type,
        name: n.name,
        color: NODE_COLOR[n.type] ?? '#64748b',
        radius: NODE_RADIUS[n.type] ?? 5,
        offline: offline.has(n.id),
      },
      geometry: { type: 'Point', coordinates: n.coords },
    })),
  };

  return { nodesFC, edgesFC };
}

/**
 * Impact overlay. With a playback `frame`, towns show their state at that
 * moment (severity, people going without); without one, the end of the run.
 */
export function resultToFeatures(result, frame = null, network = null) {
  if (!result) return { demandFC: EMPTY_FC, edgesFC: EMPTY_FC };

  const demandFC = {
    type: 'FeatureCollection',
    features: result.nodes
      .filter((n) => n.type === 'demand')
      .map((n) => {
        const now = frame ? townAt(frame, n) : n;
        const share = n.population ? Math.min(1, now.people_affected / n.population) : 0;
        return {
          type: 'Feature',
          properties: {
            id: n.id,
            name: n.name,
            severity: now.severity,
            color: SEVERITY_COLOR[now.severity],
            people: now.people_affected,
            unmet: n.unmet_fraction,
            // radius grows with population; the fill darkens as people go without
            radius: 8 + Math.sqrt(n.population) / 45,
            fill: 0.12 + 0.55 * Math.sqrt(share),
            stroke: 1.5 + 3 * Math.sqrt(share),
          },
          geometry: { type: 'Point', coordinates: n.coords },
        };
      }),
  };

  const paths = segmentIndex(network);
  const edgesFC = {
    type: 'FeatureCollection',
    features: result.edges.flatMap((e) =>
      segmentFeatures(e, paths.get(e.id) ?? edgeSegments(e), {
        onroad: paths.has(e.id),
        closed: e.closed,
        saturated: e.saturated,
        utilization: e.utilization,
      })
    ),
  };

  return { demandFC, edgesFC };
}

// ---------------------------------------------------------------- moving goods

const KM_PER_HOUR = 35; // visual speed of a shipment, in simulated km per hour
const MIN_HOURS = 1.5; // short local trips still stay on screen for a moment
const MAX_HOURS = 8;

function km(a, b) {
  const r = Math.PI / 180;
  const dLat = (b[1] - a[1]) * r;
  const dLon = (b[0] - a[0]) * r;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[1] * r) * Math.cos(b[1] * r) * Math.sin(dLon / 2) ** 2;
  return 12742 * Math.asin(Math.sqrt(h));
}

/** A polyline with its cumulative length, for placing points along it. */
function measure(coords) {
  const cum = [0];
  for (let i = 1; i < coords.length; i++) cum.push(cum[i - 1] + km(coords[i - 1], coords[i]));
  return { coords, cum, length: cum[cum.length - 1] };
}

/** The point `f` (0–1) of the way along a measured polyline. */
function pointAlong(line, f) {
  const { coords, cum, length } = line;
  if (coords.length < 2 || length <= 0) return coords[0];
  const d = f * length;
  let lo = 0;
  let hi = cum.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (cum[mid] <= d) lo = mid;
    else hi = mid;
  }
  const span = cum[hi] - cum[lo] || 1;
  const t = (d - cum[lo]) / span;
  const a = coords[lo];
  const b = coords[hi];
  return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
}

/**
 * Routes carrying food in the run, with how many shipments to draw on each.
 * Shipments follow the route's road path when the network has one.
 */
export const GOODS_COLOR = { raw: '#1e3a8a', product: '#059669', saturated: '#dc2626' };

export function flowPaths(result, network = null) {
  if (!result) return [];
  const roads = segmentIndex(network);
  const typeOf = new Map((network?.nodes ?? result.nodes ?? []).map((n) => [n.id, n.type]));
  const edges = result.edges.filter((e) => !e.closed && e.flow_tpd > 0.05 && e.coords?.length >= 2);
  const max = Math.max(1, ...edges.map((e) => e.flow_tpd));
  return edges.map((e) => {
    const segs = roads.get(e.id);
    const coords = segs ? segs.flatMap((sg, i) => (i ? sg.coords.slice(1) : sg.coords)) : e.coords;
    const line = measure(coords);
    return {
      line,
      hours: Math.min(MAX_HOURS, Math.max(MIN_HOURS, line.length / KM_PER_HOUR)),
      dots: Math.max(1, Math.min(5, Math.round((e.flow_tpd / max) * 5))),
      // raw produce leaving farms vs. processed / packaged goods
      color: e.saturated ? GOODS_COLOR.saturated : typeOf.get(e.source) === 'farm' ? GOODS_COLOR.raw : GOODS_COLOR.product,
    };
  });
}

/** Shipment positions at continuous simulated hour `hour`. */
export function flowDotsAt(paths, hour) {
  const features = [];
  for (const p of paths) {
    for (let i = 0; i < p.dots; i++) {
      const f = (((hour / p.hours + i / p.dots) % 1) + 1) % 1;
      features.push({
        type: 'Feature',
        properties: { color: p.color },
        geometry: { type: 'Point', coordinates: pointAlong(p.line, f) },
      });
    }
  }
  return { type: 'FeatureCollection', features };
}
