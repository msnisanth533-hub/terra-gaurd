# TerraGuard India — functional district weather-monitoring platform

This is a real Flask + SQLite web application. It retrieves weather-model data from Open-Meteo, maps district polygons, samples multiple points inside a selected district, aggregates the returned model fields, and stores each retrieval in SQLite.

## Implemented
- National district polygon layer import (automatic NWIC archive attempt on startup; manual GeoJSON/ZIP import in the UI if the source is unavailable).
- Search by district/state and interactive Leaflet map.
- Per-district weather retrieval using up to seven spatial sample points inside each district polygon.
- Aggregated previous 24h, next 24h and next 72h precipitation, temperature, humidity and soil-moisture model fields.
- SQLite persistence, historical observations, health endpoint and summary endpoint.
- JSON API endpoints documented below.

## Important limits — read before presenting
This is a functional district weather-monitoring and data-collection system, NOT a validated landslide early-warning or risk-prediction system. It does not generate a landslide probability or issue alerts. Open-Meteo data are numerical weather-model outputs; the district estimate is a mean of up to seven sample points, not a measured district-wide rainfall total. Weather-model resolution, terrain effects and local gauge differences matter. Do not use it for emergency decisions.

A validated landslide model requires authorized susceptibility layers, historical landslide and non-event inventories, rainfall observations/forecasts, geology/slope/land-cover/drainage covariates, and independent temporal/spatial validation with domain experts. GSI explains the role of these datasets and validation in its methodology.

## Run locally (Windows)
1. Install Python 3.11.
2. Extract this folder.
3. Open Command Prompt inside `TerraGuard-India-Functional`.
4. Run `py -m venv .venv`
5. Run `.venv\\Scripts\\activate`
6. Run `pip install -r requirements.txt`
7. Run `python app.py`
8. Open `http://127.0.0.1:5000`

Internet access is required for boundary download (or manual import) and weather API retrieval.

## District boundary setup
The app attempts to fetch the Survey of India / NWIC GeoJSON ZIP on startup. The NWIC page describes a 733-district boundary dataset. If the host cannot download the archive, download the GeoJSON resource from the official dataset page and use **Dataset Setup → Import district boundaries** in the dashboard. Boundary data are stored locally in `data/india_districts.geojson` and the district table. Confirm dataset vintage and district naming against the official portal before formal research use.

Official source: https://nwdp.nwic.gov.in/dataset/district-boundary

## Deploy on Render
1. Push the contents of this folder to a GitHub repository (not the parent folder).
2. In Render, create a Blueprint and connect the repository; it reads `render.yaml`.
3. Deploy. Ensure a persistent disk is attached at `/var/data`; otherwise SQLite data may be lost on restart/redeploy.
4. Open the Render URL and `/api/health`.
5. If no district polygons loaded, import the official NWIC GeoJSON/ZIP through the dashboard.

## API
- `GET /api/health` — service and district count
- `GET /api/districts?q=...` — search districts
- `GET /api/boundaries` — GeoJSON FeatureCollection
- `POST /api/monitor/<district_id>` — retrieve and store weather data for a district
- `GET /api/history/<district_id>` — latest 50 snapshots
- `GET /api/summary` — district and observation counts
- `GET /api/export/<district_id>` — stored observations as JSON
- `POST /api/admin/import-boundaries` — multipart form upload with `file` field (GeoJSON or ZIP)

## Data providers and references
- Open-Meteo Forecast API: https://open-meteo.com/en/docs
- Survey of India / NWIC district boundaries: https://nwdp.nwic.gov.in/dataset/district-boundary
- GSI Landslide Hazard / methodology: https://gsi.gov.in/landslide-hazard/
- GSI Bhusanket portal: https://bhusanket.gsi.gov.in/

Respect provider attribution, usage terms, and rate limits. For high-volume national automated collection, obtain appropriate data-service agreements and implement a scheduled queue, caching, retries and monitoring rather than firing requests for all districts simultaneously.
