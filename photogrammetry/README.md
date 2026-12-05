# Photogrammetry & Indian Drone Data Blueprint
## SIH26011: 3D ULPIN Generation & Vertical Property Mapping System

---

## 1. Executive Summary & Objective

In **SIH26011 (3D ULPIN Generation & Vertical Property Mapping)**, the biggest challenge is bridging the gap between raw physical reality and structured 3D spatial cadastre.

Conventional land administration in India records only 2D land parcels via **Bhu-Aadhaar (2D ULPIN)**. However, modern Indian cities are developing vertically and underground. To map multi-storey apartments, basements, and elevated transit corridors, 2D boundaries are insufficient. 

**Drone Photogrammetry** provides the foundational spatial raw material:
1. **True Orthomosaic (GeoTIFF)**: A distortion-free, georeferenced orthophoto providing the exact 2D building footprint.
2. **Digital Surface Model (DSM) & Digital Terrain Model (DTM)**: Continuous elevation surfaces providing ground reference ($Z_{\text{ground}}$) and rooftop height ($Z_{\text{roof}}$).
3. **Dense 3D Point Cloud (.las / .laz)**: Spatial coordinates $(X, Y, Z)$ capturing balconies, floor setbacks, and facade geometry.
4. **Textured 3D Meshes & 3D Tiles**: OGC-compliant 3D models streamed natively into CesiumJS for volumetric inspection.

---

## 2. Open-Source Photogrammetry Model Comparison

| Engine | Best For | Core Algorithm | Output Formats | Suitability for 3D ULPIN |
|---|---|---|---|---|
| **OpenDroneMap (ODM) / WebODM / PyODM** | **Aerial Drone Surveys & GIS Cadastre** | Structure-from-Motion (OpenSfM) + Multi-View Stereo (OpenMVS) | • Orthophoto GeoTIFF<br>• DSM / DTM GeoTIFF<br>• Point Cloud (.las/.laz)<br>• 3D Tiles (`tileset.json`)<br>• 3D Mesh (.obj/.ply) | **#1 Primary Recommendation.** Native GIS georeferencing, GCP support, direct 3D Tiles export for Cesium. |
| **COLMAP + OpenMVS** | **Research-grade SfM & High-Rise Facades** | Incremental SfM + PatchMatch Stereo | • Camera poses<br>• Dense point cloud<br>• Textured mesh (.ply/.obj) | Exceptional for tall vertical apartment towers with oblique facade angles (Mumbai/Bengaluru high-rises). Requires post-processing for GIS georeferencing. |
| **AliceVision / Meshroom** | **Object / Facade Close-Up Inspection** | Node-based SfM + DepthMap + Texturing | • 3D Mesh (.obj)<br>• Textures (.png) | Good for small architectural assets, but lacks native geospatial tile pyramids for large drone flights. |
| **3D Gaussian Splatting (3DGS / Nerfstudio)** | **Photorealistic Real-Time Visualization** | Differentiable Gaussian Splatting | • Splat PLY / SOG | Incredible visual fidelity for live demos. However, Gaussians are volumetric radiance representations, not CAD solids; must be meshed via **SuGaR** or **2DGS** for cadastral boundaries. |

---

## 3. Indian Drone Ecosystem & Cadastral Standards

### A. The SVAMITVA Scheme Benchmark
The **SVAMITVA Scheme** (Survey of Villages and Mapping with Improvised Technology in Village Areas) run by the **Ministry of Panchayati Raj (MoPR)** and the **Survey of India (SoI)** is India's largest active drone mapping initiative:
- **Flight Height**: 100m – 120m Above Ground Level (AGL).
- **Ground Sampling Distance (GSD)**: $\le 5\text{ cm/pixel}$ (sufficient to resolve individual parcel boundary stones and walls).
- **Image Overlap**: Minimum 80% longitudinal (forward) overlap, 70% lateral (side) overlap to avoid blind spots around tall structures.
- **Accuracy Benchmark**: Horizontal accuracy $\le 10\text{ cm}$, vertical accuracy $\le 20\text{ cm}$ using Ground Control Points (GCPs).

### B. Survey of India (SoI) CORS Network
- India has established a nationwide network of **Continuous Operating Reference Stations (CORS)**.
- Drones equipped with RTK (Real-Time Kinematic) or PPK (Post-Processed Kinematic) GNSS receivers connect to the SoI CORS network to achieve **sub-centimeter phase positioning**, eliminating the need for dozens of manual physical survey markers.

### C. Coordinate Reference Systems (CRS) in India
- **WGS 84 Geographic (EPSG:4326)**: Standard for GPS/GNSS and CesiumJS globe coordinates.
- **WGS 84 / UTM Zone 43N (EPSG:32643)**: Western India ($66^\circ\text{E}$ to $72^\circ\text{E}$ & $72^\circ\text{E}$ to $78^\circ\text{E}$), covering Mumbai, Pune, Gujarat, and Western Karnataka/Bengaluru.
- **WGS 84 / UTM Zone 44N (EPSG:32644)**: Central/Eastern Peninsula ($78^\circ\text{E}$ to $84^\circ\text{E}$), covering Eastern Bengaluru, Hyderabad, and Chennai.
- **WGS 84 / India Zone (EPSG:7755)**: Survey of India's national unified LCC projection for cadastral data.

### D. DGCA & Digital Sky Airspace Rules
- **Green Zones**: Up to 400 ft (120m) AGL requires no prior flight permission for compliant micro/small drones.
- **Yellow / Red Zones**: Near airports or defense corridors; requires digital flight plan clearance via the Digital Sky platform.

---

## 4. End-to-End Implementation Architecture

```text
               +------------------------------------------+
               |        Drone Aerial Survey Grid          |
               |  (Overlapping JPGs + RTK GPS/EXIF tags)  |
               +------------------------------------------+
                                    |
                                    v
               +------------------------------------------+
               |       OpenDroneMap (NodeODM Engine)      |
               |   --orthophoto-resolution 2.5 --dsm      |
               |   --pc-las --3d-tiles                    |
               +------------------------------------------+
                                    |
          +-------------------------+-------------------------+
          |                         |                         |
          v                         v                         v
+-------------------+     +-------------------+     +-------------------+
|  Orthomosaic.tif  |     |      DSM.tif      |     |  3D Tiles Folder  |
| (2D GeoTIFF 2.5cm)|     | (Elevation Model) |     |  (tileset.json)   |
+-------------------+     +-------------------+     +-------------------+
          |                         |                         |
          |  [Footprint Polygon]    |  [Ground/Roof Z]        |
          +------------+------------+                         |
                       |                                      |
                       v                                      |
     +------------------------------------+                   |
     |   Vertical Property Slicer         |                   |
     |   • Computes Height = Roof - Ground|                   |
     |   • Slices levels (B1, G, L1..N)   |                   |
     |   • Computes 3D Volume (m³)        |                   |
     +------------------------------------+                   |
                       |                                      |
                       v                                      |
     +------------------------------------+                   |
     |   3D Topology Validation Engine    |                   |
     |   • 2D non-self-intersecting check |                   |
     |   • Watertight solid verification  |                   |
     |   • Parcel containment check       |                   |
     +------------------------------------+                   |
                       |                                      |
                       v                                      |
     +------------------------------------+                   |
     |   Deterministic 3D ULPIN Engine    |                   |
     |   3D-IN-BLR-F04-A8F29C             |                   |
     +------------------------------------+                   |
                       |                                      |
                       v                                      v
     +------------------------------------------------------------------+
     |                 CesiumJS 3D Interactive Viewer                   |
     |  • Google Photorealistic 3D Tiles + Cesium Ion Terrain           |
     |  • Cadastral Parcel Boundaries draped on terrain                 |
     |  • Dynamic Floor Slicing & Exploded Vertical Inspection          |
     |  • Real-time 3D ULPIN & Provenance Audit Inspection              |
     +------------------------------------------------------------------+
```

---

## 5. Quick-Start: Real Reconstruction from Drone Photos

### What is real and what is demo

| Path | Input | Output | Label |
|---|---|---|---|
| `python -m photogrammetry.run_survey` | A folder of geotagged drone photos | Orthophoto, DSM, DTM, point cloud from OpenDroneMap; building footprints, heights, floors | `DERIVED` (footprint, height), `INFERRED` (floors) |
| `POST /api/drone/process` | Nothing but a survey id | A placeholder building pushed through the slicer and validator | `SYNTHETIC` |

### A. Start a NodeODM worker

```bash
docker compose up -d nodeodm                    # CPU, any machine
docker compose --profile gpu up -d nodeodm-gpu  # NVIDIA GPU (NVIDIA Container Toolkit required)
```

Run one of them. Both listen on `127.0.0.1:3000`; point the API elsewhere with `NODEODM_URL`
(and `NODEODM_TOKEN` if the worker requires one).

### Processing profiles: pick what your hardware can handle

| Profile | For | Surfaces | Mesh / 3D Tiles | RAM for 100 x 12 MP photos |
|---|---|---|---|---|
| `lite` | Laptops, integrated graphics | 20 cm DEM, 10 cm orthophoto | no / no | ~4 GB |
| `standard` | Most desktops | 10 cm DEM, 5 cm orthophoto | yes / yes | ~7 GB |
| `high` | Workstations | 5 cm DEM, 3 cm orthophoto | yes / yes | ~15 GB |
| `ultra` | Servers, GPU workers | 2.5 cm DEM, 2 cm orthophoto, classified point cloud | yes / yes | ~34 GB |

Memory estimates follow OpenDroneMap's published sizing (about 16 GB for 250 photos at default
quality) and scale with photo count and megapixels. `--profile auto` (the default) reads the
worker's RAM and cores and picks the best profile that fits with 15 % headroom; any profile can be
forced. The GPU worker speeds up feature extraction and dense matching; it does not change what a
profile produces. Every profile keeps the DSM and DTM the building extractor needs.

### B. Run a survey end to end

```bash
pip install -r requirements.txt
python -m photogrammetry.run_survey \
    --images /path/to/drone/photos \
    --out runs/my-survey \
    --city bengaluru \
    --profile auto          # or lite / standard / high / ultra
```

Steps: photos are uploaded to NodeODM in batches; Structure-from-Motion and
Multi-View Stereo build the orthophoto, DSM and DTM; the building extractor
finds roofs in `nDSM = DSM - DTM` (vegetation and rough tree crowns removed);
each building is sliced into floors and validated. Results:

- `runs/my-survey/buildings.json` - every building with footprint, ground and roof elevation, floors, validation report and provenance
- `runs/my-survey/buildings.geojson` - footprints for QGIS / Cesium
- `runs/my-survey/odm/` - all OpenDroneMap products

Useful flags: `--odm-dir` re-runs extraction on an existing ODM output without
reprocessing, `--min-height` / `--min-area` tune the extractor, `--debug` writes
the intermediate masks as GeoTIFFs.

A public test set: `https://github.com/OpenDroneMap/odm_data_toledo` (87 DJI
photos of a church and houses).

### C. Jobs API (what the web UI uses)

Start the backend (`uvicorn backend.api.main:app`) with a worker running, then:

```bash
curl localhost:8000/api/drone/hardware?images=87          # worker capacity + recommended profile
curl -F photos=@IMG_0001.JPG -F photos=@IMG_0002.JPG ... \
     -F name="Ward 12" -F city=bengaluru -F profile=standard \
     localhost:8000/api/drone/jobs                          # upload and start
curl localhost:8000/api/drone/jobs/<id>                    # status, progress, ODM log tail
curl localhost:8000/api/drone/jobs/<id>/buildings.geojson  # footprints
curl -X POST localhost:8000/api/drone/jobs/<id>/extract \
     -H 'Content-Type: application/json' -d '{"min_height_m": 3.5}'   # re-tune without reprocessing
curl -X POST localhost:8000/api/drone/jobs/<id>/publish    # show the buildings in the 3D viewer
```

Jobs live in `runs/<id>/` (`ULPIN_RUNS_DIR` to move it) and survive restarts: a job waiting on
NodeODM re-attaches to its task. `ULPIN_SAMPLE_DATASETS=/path/to/datasets` exposes server-side photo
folders (one sub-folder per dataset) through `POST /api/drone/jobs/from-sample`, so a demo does not
have to upload hundreds of megabytes through the browser. Limits: `ULPIN_MAX_PHOTOS` (default 2000),
`ULPIN_MAX_PHOTO_MB` (default 80), `ULPIN_MAX_ACTIVE_JOBS` (default 3), `ULPIN_MIN_FREE_DISK_GB`
(default 5; new jobs and uploads are refused below it), `ULPIN_ODM_UNREACHABLE_S` (default 900: how
long a busy or restarting worker may drop requests before a job is failed). Large uploads are spooled to `TMPDIR`; point it at a disk, not a
RAM-backed `/tmp`.

### Photo check (preflight)

Before anything is uploaded to the worker, every photo's EXIF/XMP is read (about 4 s for 87 photos)
and the survey is checked: photos with GPS (or a `gcp_list.txt`), cameras, flight height, ground
resolution, flight area, and forward/side overlap estimated from GPS spacing and the photo
footprint. Too few photos, or too little GPS without ground control, stop the job immediately;
low overlap, mixed cameras and uneven flight height are warnings. The CLI prints the same report
(`--skip-preflight` overrides a failure), jobs store it, and sample datasets have
`GET /api/drone/samples/<name>/preflight`.

### D. Seeing a survey on the globe

Every finished job gets web overlays (`GET /api/drone/jobs/<id>/overlays`):

- the orthophoto warped to EPSG:4326 as a transparent PNG (`.../overlays/orthophoto.png`), shown
  under the footprints in the studio and draped on the globe;
- the OpenDroneMap 3D Tiles mesh (`.../tiles/...`, standard profile and up), loaded into Cesium.

ODM heights follow the photos' GPS altitude, usually above mean sea level, while Cesium uses
ellipsoid heights; the difference (the geoid undulation) is tens of metres: roughly -85 m around Bengaluru, -33 m in
Ohio. The viewer samples the terrain at the survey centre and lifts the mesh so the survey's ground
sits on it. "Publish to globe" in the studio adds both layers; the **Drone Surveys** entry in Layers
toggles them, and published surveys return after a reload.

### E. Measured on real data

OpenDroneMap's Toledo set (87 DJI photos, two cameras, ~120 m, 5 cm GSD; a hall, three houses, a
garage, a forest edge and autumn trees):

| Extractor version | Detections | Real buildings | Trees |
|---|---|---|---|
| DSM height + green test + DSM roughness | 28 | 6 | 22 |
| + point-cloud height spread | 19 | 5 (+1 merged with a tree) | 14 |
| + orthophoto texture, canopy limit 20 % | **6** | **6** | **0** |

Why: ODM smooths its DSM (51-pixel filter), so tree crowns are as smooth as roofs there; autumn
leaves are not green; and ODM's point classifier labelled most of the forest as "building". What
separates them is the photo (roof texture median 7–13 vs 15–37 for crowns, 0–255 scale) and the
raw point cloud (share of 1 m cells whose non-ground points spread over 0.5 m: ≤ 15 % on roofs,
19–83 % on crowns). Remaining misses: the bottom house comes out in two pieces where trees overhang
it, and the north house's lower east wing is not found. Heights are p90 of DSM − DTM: 3.6–6.6 m for
these one- and two-storey buildings.

Memory: ODM's defaults (feature quality high, point cloud medium) on these 87 × 12 MP photos peaked
at 6.5 GB (meshing), in line with the `standard` estimate.

Recovering a run without DEMs: restart the ODM task with `rerun-from: odm_georeferencing` (not
`odm_dem`) and `dsm`/`dtm` on. Ground points are classified in the georeferencing stage; starting
later leaves no ground points and the DTM step allocates an empty-extent raster and is killed.

### F. Limits to state honestly

- Footprints are roof outlines seen from above; eaves overhang the walls.
- Floor counts are inferred from height (4 m ground floor, 3 m above) unless a plan supplies them.
- Basements are never observed by aerial sensors; the pipeline does not create them from drone data.
- Nothing here is a legal boundary. Every record carries `legal_status: NOT A LEGAL BOUNDARY`.

---

## 6. SIH Demo & Defense Strategy

When presenting to SIH judges, emphasize the following key technical points:
1. **Separation of Inferred vs. Authoritative Geometry**:
   - Drone photogrammetry infers external building envelopes. It does not replace registered legal deeds.
   - We clearly label all derived spatial objects with their exact confidence class (`DERIVED` for measured envelopes, `INFERRED` for floors from height, `ASSUMED` for anything no sensor saw, `SYNTHETIC` for demo data).
2. **Determinism in 3D ULPINs**:
   - Our 3D ULPIN generator produces deterministic spatial hashes based on physical location, vertical level, and height bounds. If the geometry is unchanged, the identifier is mathematically identical.
3. **Rigorous 3D Topology Validation**:
   - We do not simply render pretty 3D boxes; every property volume must pass 6 automated topological checks (watertightness, floor ordering, non-overlap, parcel containment, non-self-intersection).
4. **Interoperability**:
   - Built on open standards: OGC 3D Tiles, CityGML concepts, GeoJSON, and WGS84 coordinates.
