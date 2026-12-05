import { useCallback, useEffect, useRef, useState } from 'react';
import ResultsView from './ResultsView.jsx';
import PreflightCard from './PreflightCard.jsx';
import { cancelJob, deleteJob, getJob, listJobs } from './api.js';
import { ACTIVE, STATUS_LABEL, fmtDuration, fmtTime, statusTone } from './format.js';

function ProgressBar({ value, tone }) {
  return (
    <div className={`ps-progress ps-tone-${tone}`} role="progressbar" aria-valuenow={Math.round(value)}
         aria-valuemin={0} aria-valuemax={100}>
      <div style={{ width: `${Math.max(2, Math.min(100, value))}%` }} />
    </div>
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
          <p className="ps-small">{job.message} in {fmtDuration(job.elapsed_s)}
            {job.odm_engine_version && ` · OpenDroneMap ${job.odm_engine_version}`}</p>
        )}
        {job.status === 'FAILED' && (
          <div className="ps-error"><strong>Failed:</strong> {job.error}</div>
        )}

        <div className="ps-row">
          {active && <button type="button" className="ps-btn" onClick={() => act(cancelJob, 'Cancel this job?')}>Cancel</button>}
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

  const changed = async (id) => {
    if (id === null) {
      onSelect(null);
      setDetail(null);
    } else {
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
