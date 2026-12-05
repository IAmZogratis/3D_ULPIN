/** Photo check before reconstruction: GPS, cameras, flight height, GSD, overlap. */
const pct = (v) => (v == null ? '–' : `${Math.round(v * 100)} %`);

export default function PreflightCard({ report, compact = false }) {
  if (!report?.stats) return null;
  const s = report.stats;
  const ov = s.overlap || {};
  const tone = report.errors?.length ? 'bad' : report.warnings?.length ? 'warn' : 'ok';
  return (
    <div className={`ps-card ps-preflight ps-preflight-${tone}`}>
      <div className="ps-card-head">
        <h4>Photo check</h4>
        <span className={`ps-chip ps-chip-${tone}`}>
          {tone === 'bad' ? 'Blocking problems' : tone === 'warn' ? 'Usable, with warnings' : 'Looks good'}
        </span>
      </div>
      <div className="ps-pf-grid">
        <div><strong>{s.with_gps}/{s.photos}</strong><span>with GPS{s.has_gcp_file ? ' + GCPs' : ''}</span></div>
        <div><strong>{s.gsd_cm ? `${s.gsd_cm} cm` : '–'}</strong><span>ground resolution</span></div>
        <div><strong>{s.flight_height_m ? `${s.flight_height_m} m` : '–'}</strong><span>flight height</span></div>
        <div><strong>{pct(ov.forward)} / {pct(ov.side)}</strong><span>overlap fwd / side</span></div>
        {!compact && <div><strong>{s.area_ha ?? '–'} ha</strong><span>flight area</span></div>}
        {!compact && <div><strong>{Object.keys(s.cameras || {}).length}</strong><span>camera{Object.keys(s.cameras || {}).length === 1 ? '' : 's'}</span></div>}
      </div>
      {report.errors?.map(e => <p key={e} className="ps-small ps-tone-bad">{e}</p>)}
      {report.warnings?.map(w => <p key={w} className="ps-small ps-warn">{w}</p>)}
    </div>
  );
}
