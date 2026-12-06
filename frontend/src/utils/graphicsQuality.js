/**
 * Graphics quality: four presets so the 3D globe runs on any GPU.
 *
 * Choice order: ?quality=<id> in the URL, then the user's saved choice, then
 * automatic detection. Most fields apply live (see applyQualityToViewer); only
 * the WebGL context's `antialias` flag needs a reload, and MSAA covers the
 * difference meanwhile.
 *
 * Fields
 *   maxDpr        cap on device-pixel-ratio used for rendering (Infinity = native)
 *   globeSseCity  globe screen-space error near a city (lower = sharper, more tiles)
 *   globeSseOrbit globe screen-space error in orbit
 *   googleSse     Google Photorealistic 3D Tiles screen-space error
 *   google3d      Google 3D Tiles on by default (heaviest layer: streams a full mesh)
 *   googleCacheMb tile cache for Google 3D Tiles
 *   osmDefault    OSM Buildings on by default
 *   msaa          MSAA samples (1 = off)
 *   fxaa          FXAA post-process (cheap)
 *   hdr           high dynamic range rendering
 *   water         animated water on the globe
 *   atmosphere    per-fragment sky atmosphere
 *   tileCacheSize globe tiles kept in memory
 *   slabDist      max camera distance (m) for floor-slab entities
 *   labelDist     max camera distance (m) for building labels
 *   spinMinMs     min ms between orbit spin frames (0 = every frame)
 *   antialias     WebGL context antialias (applies at load)
 *   prewarm       pre-load pilot-city tiles after start
 */

export const QUALITY_PRESETS = {
  low: {
    id: 'low', label: 'Low',
    summary: 'Integrated or old GPUs, software rendering, battery saving. Satellite imagery and the '
      + 'cadastre volumes only; Google 3D mesh off (turn it on in Layers if wanted).',
    maxDpr: 1, globeSseCity: 6, globeSseOrbit: 12, googleSse: 32, google3d: false, googleCacheMb: 128,
    osmDefault: false, msaa: 1, fxaa: true, hdr: false, water: false, atmosphere: false,
    tileCacheSize: 200, slabDist: 2500, labelDist: 5000, spinMinMs: 50, antialias: false, prewarm: false,
  },
  balanced: {
    id: 'balanced', label: 'Balanced',
    summary: 'Laptops and mid-range GPUs. Google 3D mesh at reduced detail, capped resolution on '
      + 'high-DPI screens, no MSAA.',
    maxDpr: 1.5, globeSseCity: 4, globeSseOrbit: 8, googleSse: 16, google3d: true, googleCacheMb: 256,
    osmDefault: false, msaa: 1, fxaa: true, hdr: false, water: false, atmosphere: true,
    tileCacheSize: 400, slabDist: 4000, labelDist: 9000, spinMinMs: 33, antialias: false, prewarm: false,
  },
  high: {
    id: 'high', label: 'High',
    summary: 'Dedicated GPUs. Full-resolution rendering, Google 3D mesh, MSAA, HDR, water.',
    maxDpr: Infinity, globeSseCity: 2, globeSseOrbit: 8, googleSse: 12, google3d: true, googleCacheMb: 384,
    osmDefault: true, msaa: 2, fxaa: true, hdr: true, water: true, atmosphere: true,
    tileCacheSize: 600, slabDist: Infinity, labelDist: Infinity, spinMinMs: 0, antialias: true, prewarm: true,
  },
  ultra: {
    id: 'ultra', label: 'Ultra',
    summary: 'High-end GPUs (8 GB+ VRAM). Sharpest terrain and 3D mesh, 4x MSAA, bigger caches. '
      + 'Uses the most bandwidth and memory.',
    maxDpr: Infinity, globeSseCity: 1.5, globeSseOrbit: 6, googleSse: 8, google3d: true, googleCacheMb: 768,
    osmDefault: true, msaa: 4, fxaa: true, hdr: true, water: true, atmosphere: true,
    tileCacheSize: 1000, slabDist: Infinity, labelDist: Infinity, spinMinMs: 0, antialias: true, prewarm: true,
  },
};

export const QUALITY_ORDER = ['low', 'balanced', 'high', 'ultra'];
const STORAGE_KEY = 'tesseract.graphicsQuality';

/** Read the GPU name from WebGL; null when WebGL is unavailable. */
export function readGpuInfo() {
  try {
    const canvas = document.createElement('canvas');
    const gl = canvas.getContext('webgl2') || canvas.getContext('webgl');
    if (!gl) return null;
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    const renderer = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
    const vendor = ext ? gl.getParameter(ext.UNMASKED_VENDOR_WEBGL) : gl.getParameter(gl.VENDOR);
    const maxTexture = gl.getParameter(gl.MAX_TEXTURE_SIZE);
    gl.getExtension('WEBGL_lose_context')?.loseContext();
    return { renderer: String(renderer || ''), vendor: String(vendor || ''), maxTexture,
             webgl2: typeof WebGL2RenderingContext !== 'undefined' && gl instanceof WebGL2RenderingContext };
  } catch {
    return null;
  }
}

/**
 * Pick a preset from the GPU name and device hints. Never picks Ultra: that is
 * an explicit choice, since its cost is bandwidth and memory, not just GPU.
 */
function shortGpu(name) {
  const m = name.match(/ANGLE \([^,]*,\s*([^,(]+?)(?:\s*\(|,|\)|$)/);
  const n = (m ? m[1] : name).trim();
  return n.length > 48 ? `${n.slice(0, 47)}…` : n;
}

export function detectQuality(gpu = readGpuInfo(), nav = typeof navigator !== 'undefined' ? navigator : {}) {
  const r = (gpu?.renderer || '').toLowerCase();
  if (gpu) gpu = { ...gpu, renderer: shortGpu(gpu.renderer || '') };
  const memory = nav.deviceMemory;              // GB, rounded; Chromium only
  const cores = nav.hardwareConcurrency || 4;
  const mobile = /android|iphone|ipad|mobile/i.test(nav.userAgent || '');

  if (!gpu) return { id: 'low', reason: 'WebGL is unavailable or blocked' };
  if (/swiftshader|llvmpipe|softpipe|software|microsoft basic render/.test(r)) {
    return { id: 'low', reason: 'software rendering: the browser has no GPU acceleration' };
  }
  if (memory && memory <= 2) return { id: 'low', reason: `${memory} GB device memory` };
  if (gpu.maxTexture && gpu.maxTexture < 8192) return { id: 'low', reason: 'old GPU (small textures)' };
  if (mobile || /mali|adreno|powervr|apple gpu/.test(r)) {
    return { id: 'balanced', reason: `mobile GPU (${gpu.renderer})` };
  }
  // Older integrated GPUs (Intel HD/UHD 6xx and earlier, Vega iGPUs) struggle at High. Current
  // ones (Intel Arc and Iris Xe, Radeon 680M/780M, Apple M) run it well, so they keep High,
  // which is what every device used before the presets existed.
  if (/\b(uhd|hd) graphics\b|vega \d+ graphics/.test(r) && !/arc|iris/.test(r)) {
    return { id: 'balanced', reason: `older integrated GPU (${gpu.renderer})` };
  }
  if ((memory && memory <= 4) || cores <= 4) {
    return { id: 'balanced', reason: `${memory ? `${memory} GB memory, ` : ''}${cores} CPU cores` };
  }
  return { id: 'high', reason: gpu.renderer ? `dedicated GPU (${gpu.renderer})` : 'capable device' };
}

export function savedQualityChoice() {
  try {
    const v = localStorage.getItem(STORAGE_KEY);
    return v && (v === 'auto' || QUALITY_PRESETS[v]) ? v : 'auto';
  } catch {
    return 'auto';
  }
}

export function saveQualityChoice(choice) {
  try { localStorage.setItem(STORAGE_KEY, choice); } catch { /* private mode */ }
}

/** The preset to use now: { id, choice: 'auto'|id, source: 'url'|'saved'|'auto', detected } */
export function resolveQuality() {
  const url = typeof window !== 'undefined' ? new URLSearchParams(window.location.search).get('quality') : null;
  const detected = detectQuality();
  if (url && QUALITY_PRESETS[url]) return { id: url, choice: url, source: 'url', detected };
  const saved = savedQualityChoice();
  if (saved !== 'auto') return { id: saved, choice: saved, source: 'saved', detected };
  return { id: detected.id, choice: 'auto', source: 'auto', detected };
}

/**
 * The live preset object the viewer reads. Mutated in place by setActiveQuality
 * so code that captured it keeps seeing current values.
 */
export const ACTIVE_QUALITY = { ...QUALITY_PRESETS[resolveQuality().id] };

export function setActiveQuality(id) {
  Object.assign(ACTIVE_QUALITY, QUALITY_PRESETS[id] || QUALITY_PRESETS.high);
  return ACTIVE_QUALITY;
}

/** Apply everything that can change without recreating the viewer. */
export function applyQualityToViewer(viewer, q = ACTIVE_QUALITY, { googleTileset, city } = {}) {
  if (!viewer || viewer.isDestroyed?.()) return;
  const scene = viewer.scene;
  const dpr = window.devicePixelRatio || 1;
  viewer.useBrowserRecommendedResolution = false;
  viewer.resolutionScale = q.maxDpr === Infinity ? 1.0 : Math.min(dpr, q.maxDpr) / dpr;
  try { scene.msaaSamples = q.msaa; } catch { /* WebGL1 has no MSAA */ }
  scene.highDynamicRange = q.hdr;
  if (scene.postProcessStages?.fxaa) scene.postProcessStages.fxaa.enabled = q.fxaa;
  const globe = scene.globe;
  if (globe) {
    globe.maximumScreenSpaceError = city ? q.globeSseCity : q.globeSseOrbit;
    globe.tileCacheSize = q.tileCacheSize;
    try { globe.showWaterEffect = q.water; } catch { /* older Cesium */ }
  }
  if (scene.skyAtmosphere) {
    try { scene.skyAtmosphere.perFragmentAtmosphere = q.atmosphere; } catch { /* older Cesium */ }
  }
  if (googleTileset && !googleTileset.isDestroyed?.()) {
    googleTileset.maximumScreenSpaceError = q.googleSse;
    googleTileset.cacheBytes = q.googleCacheMb * 1024 * 1024;
    googleTileset.maximumCacheOverflowBytes = (q.googleCacheMb / 2) * 1024 * 1024;
  }
  scene.requestRender();
}
