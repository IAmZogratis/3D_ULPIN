# Tesseract frontend

React + Vite + CesiumJS client for the 3D ULPIN cadastre: the globe, pilot cities, vertical
property volumes, and the drone photogrammetry studio.

## Run

```bash
npm install
npm run dev          # http://localhost:5173, expects the API on http://localhost:8000
npm run build        # production bundle in dist/
npm test             # unit tests (node --test, no extra dependencies)
npm run lint         # oxlint
```

## Configuration

Set these in `frontend/.env.local` (never commit it):

| Variable | Purpose |
|---|---|
| `VITE_BACKEND_URL` | API base URL (default `http://localhost:8000`) |
| `VITE_CESIUM_ION_TOKEN` | Cesium ion token for terrain, imagery and the Google 3D mesh via ion |
| `VITE_GOOGLE_MAPS_API_KEY` | Optional: stream Google Photorealistic 3D Tiles directly |

## Graphics quality

The globe runs on any GPU. The **Graphics** button (bottom left) offers four presets:

| Preset | For | What changes |
|---|---|---|
| Low | Integrated/old GPUs, software rendering, battery | Resolution capped at 1x DPR, coarse terrain, Google 3D mesh off (not even downloaded), no MSAA/HDR/water |
| Balanced | Laptops, mid-range and mobile GPUs | Google mesh at reduced detail, DPR capped at 1.5, no MSAA |
| High | Dedicated GPUs | Full resolution, Google mesh, 2x MSAA, HDR, water |
| Ultra | High-end GPUs | Sharpest terrain and mesh, 4x MSAA, larger tile caches |

**Auto** (the default) reads the GPU name from WebGL plus device memory and core count:
software renderers get Low, integrated and mobile GPUs Balanced, dedicated GPUs High. Ultra is
never chosen automatically. Changes apply immediately, without reloading, and are remembered per
device. `?quality=low|balanced|high|ultra` in the URL overrides the saved choice (handy for demos
and testing). The menu shows the average time to draw a frame, so the effect of a preset is visible.

While the full-screen photogrammetry studio is open, the globe stops rendering.
