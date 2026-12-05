# 3D ULPIN Generation & Vertical Property Mapping System

## Project purpose

This repository is a hackathon-grade blueprint and implementation contract for SIH26011:
**3D ULPIN Generation and Vertical Property Mapping System**.

The goal is to build a **city-agnostic 3D cadastral/vertical-property engine** that can ingest heterogeneous geospatial inputs, construct validated 3D property volumes, associate them with parent parcels/buildings, and generate a proposed 3D spatial identifier layer.

### Initial pilot cities

- Bengaluru, India — primary development pilot
- Mumbai, India — primary Indian validation pilot
- Singapore — international 3D-cadastre benchmark
- Rotterdam/Amsterdam, Netherlands — international geospatial/LiDAR benchmark

The four-city design is intentional: the core engine must not be hard-coded to one city's data model.

## Critical scope distinction

This project is a **technical prototype and spatial identity layer**. It must never claim that a generated identifier is an official government ULPIN, title, ownership certificate, or legal property right unless an authorized authority explicitly confirms that status.

Likewise, geometry derived from imagery/LiDAR must not be presented as proof of legal unit boundaries unless authoritative cadastral/building-plan data establishes those boundaries.

## Core pipeline

Data adapters -> normalization/CRS -> building/parcel ingestion -> 3D reconstruction -> vertical segmentation -> volumetric parcel generation -> topology validation -> identifier generation -> PostGIS/3D Tiles -> CesiumJS visualization -> audit trail.

## Non-negotiable engineering principles

1. Preserve source data and provenance.
2. Never silently alter authoritative input.
3. Never silently overwrite the PS or approved solution.
4. Every material project change must be appended to `progress.md`.
5. Errors and their fixes must be logged concisely.
6. Prefer deterministic geometry and identifiers.
7. Separate inferred geometry from authoritative geometry.
8. Treat city-specific ingestion as an adapter, not a rewrite of the core engine.
9. Validate before publishing a 3D property volume.
10. Build for scale, but demonstrate a controlled pilot first.

## Quick start

```bash
./run.sh                 # Linux / macOS: API on :8000, frontend on :5173 (first run installs deps)
./run.sh --odm           # also start a NodeODM worker for drone photogrammetry (Docker)
run.bat                  # Windows (expects .venv and frontend/node_modules to exist)
```

Configuration lives in `.env` (backend) and `frontend/.env.local` (frontend); see `.env.example` and
`frontend/.env.example`. Without a Cesium ion token the globe still runs with ArcGIS imagery and
flat terrain.

- **Drone photogrammetry**: real reconstruction with OpenDroneMap, building extraction, floors,
  validation and prototype 3D IDs. Processing profiles (lite / standard / high / ultra) match the
  hardware; see `photogrammetry/README.md`.
- **Graphics quality**: the globe has Low / Balanced / High / Ultra presets with auto-detection, so it
  runs on integrated GPUs too; see `frontend/README.md`.

Tests: `pytest` (backend and photogrammetry) and `cd frontend && npm test && npm run lint`.

## Repository map

- `ps.md`, `ps-2.md` — locked problem statement (ps-2 is the complete transcription)
- `solution.md` — locked baseline proposed solution
- `ai-rules.md`, `AGENT_CONTRACT.md` — rules for anyone (human or tool) changing the repo
- `progress.md` — append-only engineering log
- `docs/` — architecture, contracts, data, pipeline, validation, AI/ML, decisions, features
- `backend/` — FastAPI cadastre API: registry, grammar, ICT, allocator, rights, T0–T4 validation
- `photogrammetry/` — drone pipeline: NodeODM client, building extraction, slicer, jobs API
- `frontend/` — React + CesiumJS client
- `ml/` — H2–H4 models (level inference, delineation, topology triage)
- `services/` — prototype building store and identifier generator used by the demo API
- `tests/` — backend unit, integration, conformance and benchmark tests
- `data/` — pilot boundaries, alignments and footprints
- `docker-compose.yml` — NodeODM workers (CPU, or NVIDIA GPU with `--profile gpu`)
- `development.md`, `testing.md` — workflow and test strategy

## Build philosophy

The hackathon implementation should prove the hardest part:

> authoritative/traceable geospatial inputs can be transformed into valid, queryable 3D property volumes and inspected from Earth level down to an individual vertical unit.

The 3D globe is the interface. PostGIS is the spatial database. The 3D ULPIN engine is the domain logic.
