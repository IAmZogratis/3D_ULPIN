export const STATUS_LABEL = {
  CREATED: 'Created',
  CHECKING: 'Checking photos',
  UPLOADING: 'Uploading',
  QUEUED: 'Queued',
  PROCESSING: 'Reconstructing',
  DOWNLOADING: 'Downloading',
  EXTRACTING: 'Finding buildings',
  COMPLETED: 'Completed',
  FAILED: 'Failed',
  CANCELED: 'Canceled',
};

export const ACTIVE = new Set(['CREATED', 'CHECKING', 'UPLOADING', 'QUEUED', 'PROCESSING', 'DOWNLOADING', 'EXTRACTING']);

export function statusTone(status) {
  if (status === 'COMPLETED' || status === 'VALID' || status === 'PASS') return 'ok';
  if (status === 'FAILED' || status === 'INVALID' || status === 'FAIL') return 'bad';
  if (status === 'CANCELED' || status === 'SKIP') return 'muted';
  if (status === 'REVIEW' || status === 'WARN') return 'warn';
  return 'busy';
}

export function fmtBytes(n) {
  if (!n) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
  return `${n.toFixed(i ? 1 : 0)} ${units[i]}`;
}

export function fmtDuration(s) {
  if (s == null) return '–';
  s = Math.round(s);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${s % 60}s`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

export function fmtTime(epochSeconds) {
  if (!epochSeconds) return '–';
  return new Date(epochSeconds * 1000).toLocaleString(undefined, {
    month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
  });
}

export const PILOT_CITIES = [
  { id: 'bengaluru', label: 'Bengaluru', country: 'IN' },
  { id: 'mumbai', label: 'Mumbai', country: 'IN' },
  { id: 'netherlands', label: 'Rotterdam (NL)', country: 'NL' },
  { id: 'singapore', label: 'Singapore', country: 'SG' },
];

/** Megapixels of the first image the browser can decode (surveys use one camera). */
export async function imageMegapixels(files) {
  for (const f of files.slice(0, 3)) {
    if (!/^image\/(jpeg|png|tiff)/.test(f.type) && !/\.(jpe?g|png|tiff?)$/i.test(f.name)) continue;
    try {
      const bmp = await createImageBitmap(f);
      const mp = (bmp.width * bmp.height) / 1e6;
      bmp.close?.();
      return mp;
    } catch { /* TIFF and some JPEGs cannot be decoded by the browser */ }
  }
  return 12;
}
