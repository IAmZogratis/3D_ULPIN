import { useEffect, useMemo, useState } from 'react';
import FootprintMap from './FootprintMap.jsx';
import {
  geojsonUrl, getAppBuildings, getJobOverlays, getJobResult, orthophotoUrl, publishJob, reextractJob, surveyLayerFor,
} from './api.js';
import { statusTone } from './format.js';

const SORTS = {
  area: (a, b) => b.area_m2 - a.area_m2,
  height: (a, b) => b.height - a.height,
  confidence: (a, b) => b.confidence - a.confidence,
};

export default function ResultsView({ job, onFlyToBuilding, onJobChanged }) {
  // Results are keyed by job and building count so a stale result is never shown.
  const resultKey = `${job.id}:${job.building_count}`;
  const [loaded, setLoaded] = useState({ key: null, data: null });
  const result = loaded.key === resultKey ? loaded.data : null;
  const setResult = (data) => setLoaded({ key: resultKey, data });
  const [error, setError] = useState('');
  const [selectedId, setSelectedId] = useState(null);
  const [sort, setSort] = useState('area');
  const [minHeight, setMinHeight] = useState(job.extraction?.min_height_m ?? 2.5);
  const [minArea, setMinArea] = useState(job.extraction?.min_area_m2 ?? 30);
  const [busy, setBusy] = useState('');

  const [overlays, setOverlays] = useState(null);
  const [showOrtho, setShowOrtho] = useState(true);
  useEffect(() => {
    let live = true;
    getJobOverlays(job.id).then(o => live && setOverlays(o)).catch(() => live && setOverlays({}));
    return () => { live = false; };
  }, [job.id]);
  const backdrop = useMemo(() => (showOrtho && overlays?.orthophoto
    ? { url: orthophotoUrl(job.id), bounds: overlays.orthophoto.bounds } : null), [showOrtho, overlays, job.id]);

  useEffect(() => {
    let live = true;
    getJobResult(job.id)
      .then(r => live && setLoaded({ key: resultKey, data: r }))
      .catch(e => live && setError(e.message));
    return () => { live = false; };
  }, [job.id, resultKey]);

  const buildings = useMemo(() => [...(result?.buildings || [])].sort(SORTS[sort]), [result, sort]);
  const selected = buildings.find(b => b.building_id === selectedId);
  const totals = useMemo(() => ({
    area: buildings.reduce((s, b) => s + b.area_m2, 0),
    floors: buildings.reduce((s, b) => s + b.floors.length, 0),
    review: buildings.filter(b => b.validation.overall_status !== 'VALID').length,
  }), [buildings]);

  const rerun = async () => {
    setBusy('extract');
    setError('');
    try {
      const r = await reextractJob(job.id, { min_height_m: Number(minHeight), min_area_m2: Number(minArea) });
      setResult(r);
      setSelectedId(null);
      onJobChanged?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy('');
    }
  };

  const publishAndView = async (buildingId) => {
    setBusy('publish');
    setError('');
    try {
      await publishJob(job.id);
      onJobChanged?.();
      const appBuildings = await getAppBuildings(job.city);
      const target = appBuildings.find(b => b.building_id === (buildingId || buildings[0]?.building_id));
      const survey = overlays ? surveyLayerFor(job, overlays) : null;
      if (target) onFlyToBuilding?.(target, appBuildings.filter(b => b.photogrammetry_job === job.id), survey);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy('');
    }
  };

  if (error && !result) return <div className="ps-error">{error}</div>;
  if (!result) return <div className="ps-dim">Loading results…</div>;

  return (
    <div className="ps-results">
      <div className="ps-stats">
        <div><strong>{buildings.length}</strong><span>buildings</span></div>
        <div><strong>{Math.round(totals.area).toLocaleString()}</strong><span>m² of roof</span></div>
        <div><strong>{totals.floors}</strong><span>inferred floors</span></div>
        <div><strong>{totals.review}</strong><span>need review</span></div>
        <div><strong>{result.stats.pixel_size_m * 100} cm</strong><span>DSM pixel</span></div>
      </div>

      <div className="ps-results-grid">
        <div>
          <FootprintMap buildings={buildings} selectedId={selectedId} onSelect={setSelectedId}
                        backdrop={backdrop} height={420} />
          <div className="ps-row ps-between ps-small">
            {overlays?.orthophoto ? (
              <label className="ps-check">
                <input type="checkbox" checked={showOrtho} onChange={e => setShowOrtho(e.target.checked)} />
                Orthophoto
              </label>
            ) : <span className="ps-dim">{overlays ? 'No orthophoto' : 'Loading orthophoto…'}</span>}
            <span className="ps-dim">{overlays?.tileset ? '3D mesh available on the globe' : 'No 3D mesh (profile without 3D Tiles)'}</span>
          </div>
          <p className="ps-dim ps-small">
            Footprints are roof outlines from the DSM; floors are inferred from height. Derived
            geometry for review, not legal boundaries. CRS {result.stats.crs}.
          </p>
        </div>

        <div className="ps-side">
          {selected ? (
            <div className="ps-card ps-detail">
              <div className="ps-card-head">
                <h4>{selected.building_id}</h4>
                <button type="button" className="ps-link" onClick={() => setSelectedId(null)}>Close</button>
              </div>
              <dl>
                <dt>Prototype 3D ID</dt><dd className="ps-mono">{selected.prototype_3d_id}</dd>
                <dt>Footprint</dt><dd>{selected.area_m2} m² · perimeter {selected.perimeter_m} m</dd>
                <dt>Height</dt><dd>{selected.height} m (median {selected.median_height} m)</dd>
                <dt>Ground / roof</dt><dd>{selected.ground_elevation} m / {selected.roof_elevation} m</dd>
                <dt>Floors</dt><dd>~{selected.estimated_floors} (inferred)</dd>
                <dt>Detection confidence</dt><dd>{Math.round(selected.confidence * 100)} %</dd>
              </dl>
              <ul className="ps-checks">
                {selected.validation.checks.map(c => (
                  <li key={c.id} className={`ps-tone-${statusTone(c.status)}`}>
                    <span>{c.status}</span>{c.name}: {c.detail}
                  </li>
                ))}
              </ul>
              {selected.notes?.map(n => <p key={n} className="ps-dim ps-small">{n}</p>)}
              <button type="button" className="ps-btn ps-btn-primary" disabled={!!busy}
                      onClick={() => publishAndView(selected.building_id)}>
                View in 3D globe
              </button>
            </div>
          ) : (
            <div className="ps-card">
              <h4>Building detection</h4>
              <p className="ps-dim ps-small">
                Re-run detection on this reconstruction without reprocessing the photos.
              </p>
              <label className="ps-slider">Minimum height <b>{minHeight} m</b>
                <input type="range" min="1" max="15" step="0.5" value={minHeight}
                       onChange={e => setMinHeight(e.target.value)} />
              </label>
              <label className="ps-slider">Minimum footprint <b>{minArea} m²</b>
                <input type="range" min="5" max="300" step="5" value={minArea}
                       onChange={e => setMinArea(e.target.value)} />
              </label>
              <button type="button" className="ps-btn" onClick={rerun} disabled={!!busy}>
                {busy === 'extract' ? 'Detecting…' : 'Re-run detection'}
              </button>
            </div>
          )}

          <div className="ps-card ps-row ps-wrap">
            <button type="button" className="ps-btn ps-btn-primary" disabled={!!busy || !buildings.length}
                    onClick={() => publishAndView(null)}>
              {busy === 'publish' ? 'Publishing…' : job.published ? 'Update globe & view' : 'Publish to globe'}
            </button>
            <a className="ps-btn" href={geojsonUrl(job.id)} download>Download GeoJSON</a>
          </div>
          {error && <div className="ps-error">{error}</div>}
        </div>
      </div>

      <div className="ps-table-wrap">
        <table className="ps-table">
          <thead>
            <tr>
              <th>Building</th>
              <th><button type="button" className="ps-link" onClick={() => setSort('area')}>Area m²</button></th>
              <th><button type="button" className="ps-link" onClick={() => setSort('height')}>Height m</button></th>
              <th>Floors</th>
              <th><button type="button" className="ps-link" onClick={() => setSort('confidence')}>Confidence</button></th>
              <th>Validation</th>
            </tr>
          </thead>
          <tbody>
            {buildings.map(b => (
              <tr key={b.building_id} className={b.building_id === selectedId ? 'is-selected' : ''}
                  onClick={() => setSelectedId(b.building_id)}>
                <td className="ps-mono">{b.building_id}</td>
                <td>{b.area_m2.toLocaleString()}</td>
                <td>{b.height}</td>
                <td>~{b.estimated_floors}</td>
                <td>{Math.round(b.confidence * 100)} %</td>
                <td><span className={`ps-chip ps-chip-${statusTone(b.validation.overall_status)}`}>
                  {b.validation.overall_status}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
        {!buildings.length && <p className="ps-dim">No buildings detected. Lower the minimum height or footprint.</p>}
      </div>
    </div>
  );
}
