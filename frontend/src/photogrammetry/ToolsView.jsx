import { useState } from 'react';
import { convertCrs } from './api.js';

const TARGETS = [
  { epsg: '', label: 'UTM zone of the point (auto)' },
  { epsg: '32643', label: 'EPSG:32643 · WGS 84 / UTM 43N (Mumbai, Bengaluru west)' },
  { epsg: '32644', label: 'EPSG:32644 · WGS 84 / UTM 44N (Hyderabad, Chennai)' },
  { epsg: '7755', label: 'EPSG:7755 · WGS 84 / India NSF LCC' },
  { epsg: '28992', label: 'EPSG:28992 · Amersfoort / RD New (Netherlands)' },
  { epsg: '3414', label: 'EPSG:3414 · SVY21 / Singapore TM' },
];

export default function ToolsView() {
  const [lat, setLat] = useState('12.9716');
  const [lon, setLon] = useState('77.5946');
  const [epsg, setEpsg] = useState('');
  const [out, setOut] = useState(null);
  const [error, setError] = useState('');

  const run = async (e) => {
    e.preventDefault();
    setError('');
    try {
      setOut(await convertCrs(Number(lat), Number(lon), epsg));
    } catch (err) {
      setOut(null);
      setError(err.message);
    }
  };

  return (
    <div className="ps-tools">
      <form className="ps-card" onSubmit={run}>
        <h3>Coordinate conversion</h3>
        <p className="ps-dim ps-small">WGS 84 latitude/longitude to a projected CRS, computed by PROJ on the server.</p>
        <div className="ps-grid">
          <label>Latitude
            <input className="ps-input" value={lat} inputMode="decimal" onChange={e => setLat(e.target.value)} />
          </label>
          <label>Longitude
            <input className="ps-input" value={lon} inputMode="decimal" onChange={e => setLon(e.target.value)} />
          </label>
          <label className="ps-span2">Target
            <select className="ps-input" value={epsg} onChange={e => setEpsg(e.target.value)}>
              {TARGETS.map(t => <option key={t.epsg} value={t.epsg}>{t.label}</option>)}
            </select>
          </label>
        </div>
        <button type="submit" className="ps-btn ps-btn-primary">Convert</button>
        {error && <div className="ps-error">{error}</div>}
        {out && (
          <dl className="ps-out">
            <dt>CRS</dt><dd>EPSG:{out.epsg} · {out.name}</dd>
            <dt>Easting</dt><dd className="ps-mono">{out.easting.toLocaleString(undefined, { minimumFractionDigits: 3 })} {out.units}</dd>
            <dt>Northing</dt><dd className="ps-mono">{out.northing.toLocaleString(undefined, { minimumFractionDigits: 3 })} {out.units}</dd>
          </dl>
        )}
      </form>

      <div className="ps-card">
        <h3>How a survey becomes 3D property volumes</h3>
        <ol className="ps-steps">
          <li><b>Structure from Motion</b> (OpenSfM) matches features across overlapping photos and solves camera positions.</li>
          <li><b>Multi-View Stereo</b> (OpenMVS) densifies the scene into a point cloud.</li>
          <li><b>DSM / DTM</b>: the surface model keeps roofs and trees; the terrain model keeps the ground.</li>
          <li><b>Building extraction</b>: height above ground = DSM − DTM; vegetation and rough tree crowns are removed; smooth roofs become footprints.</li>
          <li><b>Vertical slicing</b>: each footprint is split into floors from ground to roof (4 m ground floor, 3 m above, unless a plan says otherwise).</li>
          <li><b>Validation</b>: ring topology, area, vertical bounds, floor order inside the envelope, parcel containment, closed volume.</li>
          <li><b>Prototype 3D IDs</b>: deterministic identifiers per building and per floor volume. Not official ULPINs.</li>
        </ol>
      </div>
    </div>
  );
}
