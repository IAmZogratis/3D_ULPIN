import { useMemo } from 'react';
import { statusTone } from './format.js';

const M_PER_DEG_LAT = 110_540;
const M_PER_DEG_LON_EQ = 111_320;

/** Local metric projection around the survey centre: fine for a few km. */
function project(buildings, backdrop) {
  const corners = backdrop ? [[backdrop.bounds[0], backdrop.bounds[1]], [backdrop.bounds[2], backdrop.bounds[3]]] : [];
  const pts = [...buildings.flatMap(b => b.footprint), ...corners];
  if (!pts.length) return null;
  const lat0 = pts.reduce((s, p) => s + p[1], 0) / pts.length;
  const lon0 = pts.reduce((s, p) => s + p[0], 0) / pts.length;
  const kx = M_PER_DEG_LON_EQ * Math.cos((lat0 * Math.PI) / 180);
  const toXY = ([lon, lat]) => [(lon - lon0) * kx, -(lat - lat0) * M_PER_DEG_LAT];
  const shapes = buildings.map(b => ({ b, ring: b.footprint.map(toXY) }));
  // An EPSG:4326 image is an axis-aligned rectangle in this projection.
  let image = null;
  if (backdrop) {
    const [x0, y0] = toXY([backdrop.bounds[0], backdrop.bounds[3]]);
    const [x1, y1] = toXY([backdrop.bounds[2], backdrop.bounds[1]]);
    image = { href: backdrop.url, x: x0, y: y0, width: x1 - x0, height: y1 - y0 };
  }
  const xs = [...shapes.flatMap(s => s.ring.map(p => p[0])), ...(image ? [image.x, image.x + image.width] : [])];
  const ys = [...shapes.flatMap(s => s.ring.map(p => p[1])), ...(image ? [image.y, image.y + image.height] : [])];
  const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
  const pad = Math.max(maxX - minX, maxY - minY) * 0.08 + 5;
  return { shapes, image, box: [minX - pad, minY - pad, maxX - minX + 2 * pad, maxY - minY + 2 * pad] };
}

function niceScale(widthM) {
  const target = widthM / 5;
  const pow = 10 ** Math.floor(Math.log10(target));
  return [1, 2, 5, 10].map(k => k * pow).find(v => v >= target) || pow;
}

export default function FootprintMap({ buildings, selectedId, onSelect, height = 360, backdrop = null }) {
  const proj = useMemo(() => project(buildings, backdrop), [buildings, backdrop]);
  if (!proj) return <div className="ps-map ps-empty" style={{ height }}>No buildings to show</div>;
  const [x, y, w, h] = proj.box;
  const bar = niceScale(w);
  const stroke = w / 400;

  return (
    <div className="ps-map" style={{ height }}>
      <svg viewBox={`${x} ${y} ${w} ${h}`} preserveAspectRatio="xMidYMid meet" role="img"
           aria-label="Extracted building footprints">
        {proj.image && (
          <image {...proj.image} preserveAspectRatio="none" className="ps-ortho">
            <title>Orthophoto from this survey</title>
          </image>
        )}
        {proj.shapes.map(({ b, ring }) => {
          const tone = statusTone(b.validation?.overall_status);
          const sel = b.building_id === selectedId;
          return (
            <polygon
              key={b.building_id}
              points={ring.map(p => p.join(',')).join(' ')}
              className={`ps-fp ps-fp-${tone}${sel ? ' ps-fp-sel' : ''}`}
              style={{ strokeWidth: sel ? stroke * 3 : stroke * 1.5 }}
              onClick={() => onSelect?.(b.building_id)}
            >
              <title>{`${b.building_id}\n${b.area_m2} m² · ${b.height} m · ~${b.estimated_floors} floors`}</title>
            </polygon>
          );
        })}
        <g transform={`translate(${x + w * 0.04}, ${y + h * 0.94})`}>
          <rect width={bar} height={stroke * 3} className="ps-scale" />
          <text y={-stroke * 4} fontSize={w / 40} className="ps-scale-text">{bar} m</text>
        </g>
        <g transform={`translate(${x + w * 0.95}, ${y + h * 0.1})`} className="ps-north">
          <path d={`M0 ${-w / 40} L${w / 110} ${w / 80} L0 ${w / 160} L${-w / 110} ${w / 80} Z`} />
          <text y={w / 22} fontSize={w / 45} textAnchor="middle">N</text>
        </g>
      </svg>
    </div>
  );
}
