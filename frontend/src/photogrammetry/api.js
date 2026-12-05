/**
 * Photogrammetry API client: /api/drone/* on the backend.
 *
 * No fallbacks: when the backend or the NodeODM worker is unreachable the
 * caller gets an error and the UI says so. Fabricated results would look like
 * a successful reconstruction.
 */

const BACKEND_BASE_URL = import.meta.env.VITE_BACKEND_URL || 'http://localhost:8000';
const BASE = `${BACKEND_BASE_URL}/api/drone`;

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function request(path, { method = 'GET', body, json, timeoutMs = 15000, signal } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  if (signal) signal.addEventListener('abort', () => controller.abort(), { once: true });
  let res;
  try {
    res = await fetch(`${BASE}${path}`, {
      method,
      body: json !== undefined ? JSON.stringify(json) : body,
      headers: json !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      signal: controller.signal,
    });
  } catch (err) {
    if (err.name === 'AbortError') throw new ApiError('The backend did not answer in time', 0);
    throw new ApiError(`Backend unreachable at ${BACKEND_BASE_URL}`, 0);
  } finally {
    clearTimeout(timer);
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = data?.detail;
    const msg = Array.isArray(detail) ? detail.map(d => d.msg).join('; ') : detail || res.statusText;
    throw new ApiError(msg, res.status);
  }
  return data;
}

export const getProfiles = () => request('/profiles');
export const getHardware = (images = 100, megapixels = 12) =>
  request(`/hardware?images=${encodeURIComponent(images)}&megapixels=${encodeURIComponent(megapixels)}`);
export const getSamples = () => request('/samples');
export const getSamplePreflight = (name) =>
  request(`/samples/${encodeURIComponent(name)}/preflight`, { timeoutMs: 120000 });
export const listJobs = () => request('/jobs');
export const getJob = (id) => request(`/jobs/${encodeURIComponent(id)}`);
export const getJobResult = (id) => request(`/jobs/${encodeURIComponent(id)}/result`, { timeoutMs: 30000 });
export const retryJob = (id, profile) =>
  request(`/jobs/${encodeURIComponent(id)}/retry`, { method: 'POST', json: profile ? { profile } : {} });
export const cancelJob = (id) => request(`/jobs/${encodeURIComponent(id)}/cancel`, { method: 'POST' });
export const deleteJob = (id) => request(`/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' });
export const reextractJob = (id, overrides) =>
  request(`/jobs/${encodeURIComponent(id)}/extract`, { method: 'POST', json: overrides, timeoutMs: 120000 });
export const publishJob = (id) => request(`/jobs/${encodeURIComponent(id)}/publish`, { method: 'POST' });
export const geojsonUrl = (id) => `${BASE}/jobs/${encodeURIComponent(id)}/buildings.geojson`;
export const convertCrs = (lat, lon, epsg) =>
  request(`/crs/convert?lat=${lat}&lon=${lon}${epsg ? `&epsg=${epsg}` : ''}`);

export const startSampleJob = (payload) =>
  request('/jobs/from-sample', { method: 'POST', json: payload, timeoutMs: 60000 });

/**
 * Upload photos as a new job. Uses XHR for upload progress (fetch has none).
 * onProgress(fraction 0..1). Returns the created job.
 */
export function uploadJob({ files, name, city, countryCode, profile, minHeight, minArea }, onProgress) {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    for (const f of files) form.append('photos', f, f.name);
    form.append('name', name);
    form.append('city', city);
    form.append('country_code', countryCode);
    form.append('profile', profile);
    if (minHeight != null && minHeight !== '') form.append('min_height_m', String(minHeight));
    if (minArea != null && minArea !== '') form.append('min_area_m2', String(minArea));

    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${BASE}/jobs`);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress?.(e.loaded / e.total); };
    xhr.onload = () => {
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch { /* non-JSON error page */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else reject(new ApiError(data?.detail || `Upload failed (${xhr.status})`, xhr.status));
    };
    xhr.onerror = () => reject(new ApiError(`Backend unreachable at ${BACKEND_BASE_URL}`, 0));
    xhr.send(form);
  });
}

/** Buildings the main app serves for a city (includes published survey buildings). */
export async function getAppBuildings(city) {
  const res = await fetch(`${BACKEND_BASE_URL}/api/buildings?city=${encodeURIComponent(city)}`);
  if (!res.ok) throw new ApiError(`Could not load buildings for ${city}`, res.status);
  return res.json();
}

export const getJobOverlays = (id) => request(`/jobs/${encodeURIComponent(id)}/overlays`, { timeoutMs: 120000 });
export const orthophotoUrl = (id) => `${BASE}/jobs/${encodeURIComponent(id)}/overlays/orthophoto.png`;
export const tilesetUrl = (id, path) =>
  `${BASE}/jobs/${encodeURIComponent(id)}/tiles/${path.split('/').map(encodeURIComponent).join('/')}`;

/** Everything the globe needs to show a survey: orthophoto drape and 3D mesh. */
export function surveyLayerFor(job, overlays) {
  return {
    jobId: job.id,
    name: job.name,
    orthophoto: overlays.orthophoto ? { url: orthophotoUrl(job.id), bounds: overlays.orthophoto.bounds } : null,
    tileset: overlays.tileset && !overlays.tileset.path.startsWith('/')
      ? { url: tilesetUrl(job.id, overlays.tileset.path), groundElevation: overlays.tileset.ground_elevation,
          center: overlays.tileset.center }
      : null,
  };
}
