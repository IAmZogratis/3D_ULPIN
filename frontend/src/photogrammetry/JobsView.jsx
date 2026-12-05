import { useCallback, useEffect, useRef, useState } from 'react';
import ResultsView from './ResultsView.jsx';
import PreflightCard from './PreflightCard.jsx';
import { cancelJob, deleteJob, getJob, listJobs, retryJob } from './api.js';
import { ACTIVE, STATUS_LABEL, fmtDuration, fmtTime, statusTone } from './format.js';

function ProgressBar({ value, tone }) {
  return (
    <div className={`ps-progress ps-tone-${tone}`} role="progressbar" aria-valuenow={Math.round(value)}
         aria-valuemin={0} aria-valuemax={100}>
      <div style={{ width: `${Math.max(2, Math.min(100, value))}%` }} />
    </div>
  );
}

const PROFILES = ['lite', 'standard', 'high', 'ultra'];

function RetryControls({ job, onRetried, onError }) {
  const suggested = job.failure?.suggested_profile;
  const [profile, setProfile] = useState(suggested || job.profile);
  const [busy, setBusy] = useState(false);
  const go = async (p) => {
    setBusy(true);
    onError('');
    try {
      onRetried(await retryJob(job.id, p));
    } catch (e) {
      onError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      {suggested && (
        <button type="button" className="ps-btn ps-btn-primary" disabled={busy} onClick={() => go(suggested)}>
          Retry with {suggested}
        </button>
      )}
      <select className="ps-input ps-input-inline" value={profile} aria-label="Profile for retry"
              onChange={e => setProfile(e.target.value)}>
        {PROFILES.map(p => <option key={p} value={p}>{p}</option>)}
      </select>
      <button type="button" className="ps-btn" disabled={busy} onClick={() => go(profile)}>Retry</button>
    </>
  );
}

function JobDetail({ job, onChanged, onFlyToBuilding }) {
  const [showLog, setShowLog] = useState(false);
  const [error, setError] = useState('');
  const active = ACTIVE.has(job.status);

  const act = async (fn, confirmText) => {
    if (confirmText && !window.confirm(confirmText)) return;
    setError('');
    try {
      await fn(job.id);
      onChanged(fn === deleteJob ? null : job.id);
    } catch (e) {
      setError(e.message);
    }
  };

  return (
    <div className="ps-detail-pane">
      <div className="ps-card">
        <div className="ps-card-head">
          <div>
            <h3>{job.name}</h3>
            <p className="ps-dim ps-small">
              {job.city} · {job.country_code} · {job.image_count} photos · {job.profile} profile
              {job.source !== 'upload' && ` · ${job.source}`} · started {fmtTime(job.started_at || job.created_at)}
            </p>
          </div>
          <span className={`ps-chip ps-chip-${statusTone(job.status)}`}>{STATUS_LABEL[job.status] || job.status}</span>
        </div>

        {active && (
          <>
            <ProgressBar value={job.progress} tone="busy" />
            <p className="ps-small">{job.message} · {fmtDuration(job.elapsed_s)} elapsed</p>
          </>
        )}
        {job.status === 'COMPLETED' && (
          <p className="ps-small">Processed in {fmtDuration(job.elapsed_s)} · {job.message}
            {job.odm_engine_version && ` · OpenDroneMap ${job.odm_engine_version}`}</p>
        )}
        {job.status === 'FAILED' && (
          <>
            {job.failure?.message && <p className="ps-warn">{job.failure.message}</p>}
            <details className="ps-small">
              <summary className="ps-dim">Error details</summary>
              <div className="ps-error">{job.error}</div>
            </details>
          </>
        )}
        {job.retry_of && <p className="ps-dim ps-small">Retry of job {job.retry_of}</p>}

        <div className="ps-row">
          {active && <button type="button" className="ps-btn" onClick={() => act(cancelJob, 'Cancel this job?')}>Cancel</button>}
          {(job.status === 'FAILED' || job.status === 'CANCELED') && (
            <RetryControls job={job} onRetried={(newJob) => onChanged(newJob.id, true)} onError={setError} />
          )}
          {!active && (
            <button type="button" className="ps-btn ps-btn-danger"
                    onClick={() => act(deleteJob, 'Delete this job and all its files?')}>Delete</button>
          )}
          {job.log_tail?.length > 0 && (
            <button type="button" className="ps-link" onClick={() => setShowLog(s => !s)}>
              {showLog ? 'Hide' : 'Show'} OpenDroneMap log
            </button>
          )}
        </div>
        {error && <div className="ps-error">{error}</div>}
        {showLog && <pre className="ps-log">{job.log_tail.join('\n')}</pre>}
      </div>

      <PreflightCard report={job.preflight} />

      {job.status === 'COMPLETED' && (
        <ResultsView job={job} onFlyToBuilding={onFlyToBuilding} onJobChanged={() => onChanged(job.id)} />
      )}
    </div>
  );
}

export default function JobsView({ selectedId, onSelect, onFlyToBuilding, onOffline }) {
  const [jobs, setJobs] = useState(null);
  const [detail, setDetail] = useState(null);
  const timer = useRef(null);

  const refresh = useCallback(async () => {
    try {
      const list = await listJobs();
      setJobs(list);
      onOffline?.(null);
      return list;
    } catch (e) {
      onOffline?.(e.message);
      setJobs(prev => prev || []);
      return null;
    }
  }, [onOffline]);

  // Poll the list while anything is running; poll faster for the open job.
  useEffect(() => {
    let live = true;
    const tick = async () => {
      const list = await refresh();
      if (!live) return;
      const open = list?.find(j => j.id === selectedId);
      if (selectedId && open) setDetail(open);
      const anyActive = list?.some(j => ACTIVE.has(j.status));
      timer.current = setTimeout(tick, anyActive ? 2500 : 10000);
    };
    tick();
    return () => { live = false; clearTimeout(timer.current); };
  }, [refresh, selectedId]);

  const changed = async (id, select = false) => {
    if (id === null) {
      onSelect(null);
      setDetail(null);
    } else {
      if (select) onSelect(id);
      setDetail(await getJob(id));
    }
    refresh();
  };

  if (jobs === null) return <div className="ps-dim">Loading jobs…</div>;

  return (
    <div className="ps-jobs">
      <aside className="ps-joblist" aria-label="Jobs">
        {jobs.length === 0 && <p className="ps-dim">No surveys yet. Start one from “New survey”.</p>}
        {jobs.map(j => (
          <button type="button" key={j.id} className={`ps-jobitem${j.id === selectedId ? ' is-active' : ''}`}
                  onClick={() => onSelect(j.id)}>
            <div className="ps-row ps-between">
              <strong>{j.name}</strong>
              <span className={`ps-dot ps-tone-${statusTone(j.status)}`} title={j.status} />
            </div>
            <div className="ps-dim ps-small">
              {STATUS_LABEL[j.status] || j.status}
              {ACTIVE.has(j.status) ? ` · ${Math.round(j.progress)}%` : ''}
              {j.status === 'COMPLETED' ? ` · ${j.building_count} buildings` : ''}
              {' · '}{fmtTime(j.created_at)}
            </div>
            {ACTIVE.has(j.status) && <ProgressBar value={j.progress} tone="busy" />}
          </button>
        ))}
      </aside>
      <section className="ps-jobmain">
        {detail && detail.id === selectedId
          ? <JobDetail job={detail} onChanged={changed} onFlyToBuilding={onFlyToBuilding} />
          : <p className="ps-dim">Select a job to see its progress and results.</p>}
      </section>
    </div>
  );
}
