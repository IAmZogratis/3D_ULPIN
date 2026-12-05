import { useEffect, useMemo, useRef, useState } from 'react';
import { getHardware, getProfiles, getSamplePreflight, getSamples, startSampleJob, uploadJob } from './api.js';
import PreflightCard from './PreflightCard.jsx';
import { PILOT_CITIES, fmtBytes, imageMegapixels } from './format.js';

const PHOTO_RE = /\.(jpe?g|tiff?|png|dng)$/i;
const AUX_FILES = new Set(['gcp_list.txt', 'geo.txt', 'image_groups.txt']);

function ProfilePicker({ profiles, recommendation, value, onChange }) {
  const verdicts = Object.fromEntries((recommendation?.profiles || []).map(v => [v.id, v]));
  return (
    <div className="ps-profiles" role="radiogroup" aria-label="Processing profile">
      {profiles.map(p => {
        const v = verdicts[p.id];
        const recommended = recommendation?.recommended === p.id;
        return (
          <button
            type="button"
            key={p.id}
            role="radio"
            aria-checked={value === p.id}
            className={`ps-profile${value === p.id ? ' is-active' : ''}${v && !v.fits ? ' is-heavy' : ''}`}
            onClick={() => onChange(p.id)}
          >
            <div className="ps-profile-head">
              <strong>{p.label}</strong>
              {recommended && <span className="ps-chip ps-chip-ok">Recommended</span>}
              {v && !v.fits && <span className="ps-chip ps-chip-warn">Too heavy</span>}
            </div>
            <p>{p.summary}</p>
            <ul className="ps-profile-facts">
              <li>{p.odm_options['dem-resolution']} cm DEM · {p.odm_options['orthophoto-resolution']} cm ortho</li>
              <li>{p.produces_mesh ? 'Textured mesh' : 'No mesh'}{p.produces_3d_tiles ? ' · 3D Tiles' : ''}</li>
              {v && <li>~{v.estimated_memory_gb} GB RAM for this survey</li>}
            </ul>
            {v?.notes?.length > 0 && <div className="ps-profile-note">{v.notes.join(' · ')}</div>}
          </button>
        );
      })}
    </div>
  );
}

export default function NewSurvey({ onCreated, onOffline }) {
  const [mode, setMode] = useState('upload');
  const [files, setFiles] = useState([]);
  const [megapixels, setMegapixels] = useState(12);
  const [samples, setSamples] = useState([]);
  const [samplePreflight, setSamplePreflight] = useState({ name: '', report: null });
  const [sample, setSample] = useState('');
  const [name, setName] = useState('');
  const [cityChoice, setCityChoice] = useState('bengaluru');
  const [customCity, setCustomCity] = useState('');
  const [country, setCountry] = useState('IN');
  const [profiles, setProfiles] = useState([]);
  const [profile, setProfile] = useState('');
  const [hwState, setHwState] = useState({ key: '', data: null });
  const [advanced, setAdvanced] = useState(false);
  const [minHeight, setMinHeight] = useState('');
  const [minArea, setMinArea] = useState('');
  const [busy, setBusy] = useState(false);
  const [uploadPct, setUploadPct] = useState(null);
  const [error, setError] = useState('');
  const folderInput = useRef(null);
  const userPickedProfile = useRef(false);

  useEffect(() => {
    getProfiles().then(d => setProfiles(d.profiles)).catch(e => onOffline?.(e.message));
    getSamples().then(setSamples).catch(() => setSamples([]));
  }, [onOffline]);

  useEffect(() => {
    if (!sample) return;
    let live = true;
    getSamplePreflight(sample).then(r => live && setSamplePreflight({ name: sample, report: r }))
      .catch(() => live && setSamplePreflight({ name: sample, report: null }));
    return () => { live = false; };
  }, [sample]);

  const photos = useMemo(() => files.filter(f => PHOTO_RE.test(f.name)), [files]);
  const totalBytes = useMemo(() => files.reduce((s, f) => s + f.size, 0), [files]);
  const imageCount = mode === 'sample'
    ? samples.find(s => s.name === sample)?.image_count || 0
    : photos.length;

  // Recommendation for this exact survey size; ignored once the size changes.
  const hwKey = imageCount ? `${imageCount}:${megapixels.toFixed(1)}` : '';
  const hardware = hwKey && hwState.key === hwKey ? hwState.data : null;
  useEffect(() => {
    if (!hwKey) return;
    let live = true;
    getHardware(imageCount, megapixels).then(hw => {
      if (!live) return;
      setHwState({ key: hwKey, data: hw });
      if (!userPickedProfile.current) setProfile(hw.recommendation.recommended);
    }).catch(() => live && setHwState({ key: hwKey, data: null }));
    return () => { live = false; };
  }, [hwKey, imageCount, megapixels]);

  const pickFiles = async (list) => {
    const chosen = Array.from(list).filter(f => PHOTO_RE.test(f.name) || AUX_FILES.has(f.name));
    setFiles(chosen);
    setError('');
    setMegapixels(await imageMegapixels(chosen.filter(f => PHOTO_RE.test(f.name))));
  };

  const city = cityChoice === 'other' ? customCity.trim().toLowerCase() : cityChoice;

  const canSubmit = !busy && profile && city && /^[A-Za-z]{2}$/.test(country) &&
    (mode === 'upload' ? photos.length >= 5 : !!sample);

  const submit = async (e) => {
    e.preventDefault();
    if (!canSubmit) return;
    setBusy(true);
    setError('');
    const jobName = name.trim() || (mode === 'sample' ? `Sample: ${sample}` : `${city} survey`);
    try {
      let job;
      if (mode === 'upload') {
        setUploadPct(0);
        job = await uploadJob({ files, name: jobName, city, countryCode: country.toUpperCase(), profile,
                                minHeight, minArea }, setUploadPct);
      } else {
        const extraction = {};
        if (minHeight !== '') extraction.min_height_m = Number(minHeight);
        if (minArea !== '') extraction.min_area_m2 = Number(minArea);
        job = await startSampleJob({ sample, name: jobName, city, country_code: country.toUpperCase(), profile,
                                     extraction: Object.keys(extraction).length ? extraction : undefined });
      }
      onCreated(job);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
      setUploadPct(null);
    }
  };

  return (
    <form className="ps-form" onSubmit={submit}>
      <section className="ps-card">
        <h3>1 · Photos</h3>
        <div className="ps-seg" role="tablist">
          <button type="button" className={mode === 'upload' ? 'is-active' : ''} onClick={() => setMode('upload')}>
            Upload photos
          </button>
          <button type="button" className={mode === 'sample' ? 'is-active' : ''} onClick={() => setMode('sample')}
                  disabled={!samples.length} title={samples.length ? '' : 'No sample datasets configured on the server'}>
            Sample dataset{samples.length ? ` (${samples.length})` : ''}
          </button>
        </div>

        {mode === 'upload' ? (
          <div
            className="ps-drop"
            onDragOver={e => e.preventDefault()}
            onDrop={e => { e.preventDefault(); pickFiles(e.dataTransfer.files); }}
          >
            <p>Drop overlapping, geotagged drone photos here (JPEG/TIFF), or</p>
            <div className="ps-row">
              <label className="ps-btn">
                Choose photos
                <input type="file" multiple accept=".jpg,.jpeg,.tif,.tiff,.png,.dng,.txt" hidden
                       onChange={e => pickFiles(e.target.files)} />
              </label>
              <button type="button" className="ps-btn" onClick={() => folderInput.current?.click()}>
                Choose folder
              </button>
              <input ref={folderInput} type="file" hidden webkitdirectory="" directory=""
                     onChange={e => pickFiles(e.target.files)} />
            </div>
            {files.length > 0 && (
              <p className="ps-dim">
                {photos.length} photos · {fmtBytes(totalBytes)} · ~{megapixels.toFixed(1)} MP
                {files.length > photos.length && ` · ${files.length - photos.length} control files`}
                {photos.length < 5 && <span className="ps-warn"> · need at least 5 photos</span>}
              </p>
            )}
            <p className="ps-dim ps-small">
              Aim for 70–80 % overlap. Photos need GPS in their EXIF, or add a <code>gcp_list.txt</code>.
            </p>
          </div>
        ) : (
          <select className="ps-input" value={sample} onChange={e => setSample(e.target.value)}>
            <option value="">Choose a dataset…</option>
            {samples.map(s => (
              <option key={s.name} value={s.name}>{s.name} · {s.image_count} photos · {s.size_mb} MB</option>
            ))}
          </select>
        )}
        {mode === 'sample' && sample && (
          samplePreflight.name === sample && samplePreflight.report
            ? <PreflightCard report={samplePreflight.report} compact />
            : <p className="ps-dim ps-small">Checking photos…</p>
        )}
      </section>

      <section className="ps-card">
        <h3>2 · Survey</h3>
        <div className="ps-grid">
          <label>Name
            <input className="ps-input" value={name} maxLength={120} placeholder="e.g. Ward 12 north block"
                   onChange={e => setName(e.target.value)} />
          </label>
          <label>City
            <select className="ps-input" value={cityChoice} onChange={e => {
              setCityChoice(e.target.value);
              const c = PILOT_CITIES.find(pc => pc.id === e.target.value);
              if (c) setCountry(c.country);
            }}>
              {PILOT_CITIES.map(c => <option key={c.id} value={c.id}>{c.label}</option>)}
              <option value="other">Other…</option>
            </select>
          </label>
          {cityChoice === 'other' && (
            <label>City name
              <input className="ps-input" value={customCity} maxLength={40} placeholder="e.g. toledo"
                     onChange={e => setCustomCity(e.target.value)} />
            </label>
          )}
          <label>Country (ISO code)
            <input className="ps-input ps-input-short" value={country} maxLength={2}
                   onChange={e => setCountry(e.target.value.toUpperCase())} />
          </label>
        </div>
      </section>

      <section className="ps-card">
        <div className="ps-card-head">
          <h3>3 · Quality</h3>
          {hardware && (
            <span className="ps-dim ps-small">
              Sized for {hardware.sized_against === 'worker' ? 'the ODM worker' : 'this machine'}:
              {' '}{(hardware.worker?.total_memory_gb ?? hardware.local.total_memory_gb)} GB RAM,
              {' '}{hardware.worker?.cpu_cores ?? hardware.local.cpu_cores} cores
              {hardware.local.cuda_capable ? `, ${hardware.local.gpus[0].name}` : ', no NVIDIA GPU'}
            </span>
          )}
        </div>
        {!imageCount && <p className="ps-dim ps-small">Pick photos to get a recommendation for this survey.</p>}
        <ProfilePicker profiles={profiles} recommendation={hardware?.recommendation} value={profile}
                       onChange={(id) => { userPickedProfile.current = true; setProfile(id); }} />
        {hardware && !hardware.worker_online && (
          <p className="ps-warn ps-small">
            NodeODM worker is offline ({hardware.worker_error}). Jobs will fail until it runs:
            {' '}<code>docker compose up -d nodeodm</code>
          </p>
        )}

        <button type="button" className="ps-link" onClick={() => setAdvanced(a => !a)}>
          {advanced ? 'Hide' : 'Show'} building detection settings
        </button>
        {advanced && (
          <div className="ps-grid">
            <label>Minimum height (m)
              <input className="ps-input" type="number" min="0.5" max="50" step="0.5" placeholder="2.5"
                     value={minHeight} onChange={e => setMinHeight(e.target.value)} />
            </label>
            <label>Minimum footprint (m²)
              <input className="ps-input" type="number" min="1" step="5" placeholder="30"
                     value={minArea} onChange={e => setMinArea(e.target.value)} />
            </label>
          </div>
        )}
      </section>

      {error && <div className="ps-error" role="alert">{error}</div>}
      <div className="ps-actions">
        {uploadPct != null && (
          <div className="ps-progress" aria-label="Upload progress">
            <div style={{ width: `${Math.round(uploadPct * 100)}%` }} />
            <span>Uploading {Math.round(uploadPct * 100)}%</span>
          </div>
        )}
        <button type="submit" className="ps-btn ps-btn-primary" disabled={!canSubmit}>
          {busy ? 'Starting…' : 'Start reconstruction'}
        </button>
      </div>
    </form>
  );
}
