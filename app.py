
import os
import io
import json
import zipfile
import sqlite3
import statistics
from datetime import datetime, timezone
from pathlib import Path
from contextlib import contextmanager

import requests
from flask import Flask, jsonify, request, render_template
from shapely.geometry import shape, mapping, Point
from shapely.prepared import prep


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

BASE = Path(__file__).resolve().parent

DATA = BASE / "data"
DATA.mkdir(exist_ok=True)

DB_PATH = os.getenv(
    "DATABASE_PATH",
    str(DATA / "terraguard.sqlite3")
)

GEOJSON_PATH = Path(
    os.getenv(
        "DISTRICT_GEOJSON_PATH",
        str(DATA / "india_districts.geojson")
    )
)

WEATHER_URL = "https://api.open-meteo.com/v1/forecast"

HTTP = requests.Session()
HTTP.headers.update({
    "User-Agent": "TerraGuard-India/2.0"
})

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 80 * 1024 * 1024


# --------------------------------------------------
# DATABASE
# --------------------------------------------------

@contextmanager
def connect():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row

    try:
        yield c
        c.commit()
    finally:
        c.close()


def init_db():
    with connect() as c:

        c.execute("""
            CREATE TABLE IF NOT EXISTS districts(
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                state TEXT,
                geometry_json TEXT NOT NULL,
                centroid_lat REAL NOT NULL,
                centroid_lon REAL NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS observations(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                district_id TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                source TEXT NOT NULL,
                sample_count INTEGER NOT NULL,
                rain_past24 REAL,
                rain_next24 REAL,
                rain_next72 REAL,
                humidity REAL,
                temperature REAL,
                soil_moisture REAL,
                hourly_json TEXT NOT NULL,
                raw_json TEXT NOT NULL,
                FOREIGN KEY(district_id) REFERENCES districts(id)
            )
        """)

        c.execute("""
            CREATE INDEX IF NOT EXISTS idx_obs_district_time
            ON observations(district_id, fetched_at DESC)
        """)


# --------------------------------------------------
# DISTRICT DATA PROCESSING
# --------------------------------------------------

def pick(props, keys):
    for k in keys:
        if props.get(k) not in (None, ""):
            return str(props[k])
    return None


def normalize_feature(f, idx):

    props = f.get("properties") or {}
    geom = f.get("geometry")

    if not geom:
        return None

    g = shape(geom)

    if g.is_empty or not g.is_valid:
        g = g.buffer(0)

    if g.is_empty:
        return None

    name = pick(props, [
        "district", "DISTRICT", "District",
        "dtname", "DTNAME", "name",
        "NAME_2", "district_n", "DIST_NAME",
        "district_name"
    ]) or f"District {idx + 1}"

    state = pick(props, [
        "state", "STATE", "State",
        "stname", "STNAME", "NAME_1",
        "state_name"
    ]) or "Unknown state"

    code = pick(props, [
        "lgd_code", "LGD_CODE",
        "district_code", "DIST_CODE",
        "dtcode", "DT_CODE", "id", "ID"
    ])

    did = f"{state.lower()}::{name.lower()}::{code or idx}"

    rp = g.representative_point()

    return (
        did,
        name,
        state,
        g,
        rp.y,
        rp.x
    )


def load_geojson_obj(obj):

    feats = (
        obj.get("features")
        if obj.get("type") == "FeatureCollection"
        else [obj]
    )

    if not isinstance(feats, list):
        raise ValueError(
            "GeoJSON must be a FeatureCollection or Feature."
        )

    rows = []

    for i, f in enumerate(feats):

        try:
            row = normalize_feature(f, i)

            if row:
                rows.append(row)

        except Exception:
            continue

    if not rows:
        raise ValueError(
            "No valid district polygons were found."
        )

    now = datetime.now(timezone.utc).isoformat()

    with connect() as c:

        c.execute("DELETE FROM districts")

        c.executemany("""
            INSERT INTO districts(
                id, name, state, geometry_json,
                centroid_lat, centroid_lon, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, [
            (
                did,
                name,
                state,
                json.dumps(mapping(geom)),
                lat,
                lon,
                now
            )
            for did, name, state, geom, lat, lon in rows
        ])

    GEOJSON_PATH.parent.mkdir(
        exist_ok=True,
        parents=True
    )

    GEOJSON_PATH.write_text(
        json.dumps(obj),
        encoding="utf-8"
    )

    return len(rows)


# --------------------------------------------------
# GEOGRAPHIC SAMPLING
# --------------------------------------------------

def sample_points(geom, limit=7):

    prepared = prep(geom)

    minx, miny, maxx, maxy = geom.bounds

    points = []

    for fy in (0.25, 0.5, 0.75):

        for fx in (0.25, 0.5, 0.75):

            point = Point(
                minx + (maxx - minx) * fx,
                miny + (maxy - miny) * fy
            )

            if prepared.contains(point):
                points.append(point)

            if len(points) >= limit:
                break

        if len(points) >= limit:
            break

    rp = geom.representative_point()

    if not any(p.distance(rp) < 1e-6 for p in points):
        points.insert(0, rp)

    return points[:limit]


# --------------------------------------------------
# WEATHER HELPERS
# --------------------------------------------------

def safe_num(value):

    try:
        return float(value) if value is not None else None

    except (ValueError, TypeError):
        return None


def avg(values):

    values = [
        safe_num(x)
        for x in values
    ]

    values = [
        x for x in values
        if x is not None
    ]

    return (
        round(statistics.mean(values), 2)
        if values else None
    )


def fetch_weather(points):

    params = {
        "latitude": ",".join(
            f"{p.y:.5f}" for p in points
        ),

        "longitude": ",".join(
            f"{p.x:.5f}" for p in points
        ),

        "current": (
            "temperature_2m,"
            "relative_humidity_2m,"
            "precipitation,"
            "wind_speed_10m"
        ),

        "hourly": (
            "precipitation,"
            "soil_moisture_0_to_7cm,"
            "relative_humidity_2m,"
            "temperature_2m"
        ),

        "past_days": 2,
        "forecast_days": 4,
        "timezone": "auto"
    }

    response = HTTP.get(
        WEATHER_URL,
        params=params,
        timeout=60
    )

    response.raise_for_status()

    data = response.json()

    return data if isinstance(data, list) else [data]


# --------------------------------------------------
# DISTRICT WEATHER MONITORING
# --------------------------------------------------

def district_summary(did):

    with connect() as c:

        district = c.execute(
            "SELECT * FROM districts WHERE id = ?",
            (did,)
        ).fetchone()

    if not district:
        raise KeyError("District not found")

    geom = shape(
        json.loads(district["geometry_json"])
    )

    points = sample_points(geom)

    weather = fetch_weather(points)

    hourly_sets = [
        w.get("hourly", {})
        for w in weather
    ]

    times = (
        hourly_sets[0].get("time") or []
    )

    rain = []
    soil = []
    humidity = []
    temperature = []

    for i, timestamp in enumerate(times):

        rain.append(avg([
            h.get("precipitation", [])[i]
            if i < len(h.get("precipitation", []))
            else None
            for h in hourly_sets
        ]))

        soil.append(avg([
            h.get("soil_moisture_0_to_7cm", [])[i]
            if i < len(h.get("soil_moisture_0_to_7cm", []))
            else None
            for h in hourly_sets
        ]))

        humidity.append(avg([
            h.get("relative_humidity_2m", [])[i]
            if i < len(h.get("relative_humidity_2m", []))
            else None
            for h in hourly_sets
        ]))

        temperature.append(avg([
            h.get("temperature_2m", [])[i]
            if i < len(h.get("temperature_2m", []))
            else None
            for h in hourly_sets
        ]))

    current_time = (
        weather[0].get("current") or {}
    ).get("time")

    idx = 0

    if times and current_time:

        current_dt = datetime.fromisoformat(
            current_time
        ).replace(tzinfo=None)

        idx = min(
            range(len(times)),
            key=lambda i: abs(
                datetime.fromisoformat(
                    times[i]
                ).replace(tzinfo=None) - current_dt
            )
        )

    past = sum(
        x or 0
        for x in rain[max(0, idx - 23):idx + 1]
    )

    next24 = sum(
        x or 0
        for x in rain[idx:idx + 24]
    )

    next72 = sum(
        x or 0
        for x in rain[idx:idx + 72]
    )

    current = [
        w.get("current") or {}
        for w in weather
    ]

    summary = {

        "district_id": did,
        "district": district["name"],
        "state": district["state"],
        "sample_count": len(points),

        "fetched_at": datetime.now(
            timezone.utc
        ).isoformat(),

        "source": (
            "Open-Meteo Forecast API; "
            "district sample-point mean"
        ),

        "current": {

            "temperature_c": avg([
                x.get("temperature_2m")
                for x in current
            ]),

            "humidity_percent": avg([
                x.get("relative_humidity_2m")
                for x in current
            ]),

            "precipitation_mm": avg([
                x.get("precipitation")
                for x in current
            ]),

            "wind_speed_kmh": avg([
                x.get("wind_speed_10m")
                for x in current
            ]),

            "soil_moisture_m3m3": (
                soil[idx] if soil else None
            )
        },

        "rainfall": {

            "previous_24h_modelled_mm": round(past, 2),
            "next_24h_forecast_mm": round(next24, 2),
            "next_72h_forecast_mm": round(next72, 2)
        },

        "hourly": [

            {
                "time": times[i],
                "precipitation_mm": rain[i],
                "soil_moisture_m3m3": soil[i],
                "humidity_percent": humidity[i],
                "temperature_c": temperature[i]
            }

            for i in range(len(times))
        ],

        "notice": (
            "District estimates are means of up to seven "
            "weather-model sample points inside the district "
            "polygon. They are not ground-station measurements, "
            "landslide probabilities, or official warnings."
        )
    }

    with connect() as c:

        c.execute("""
            INSERT INTO observations(
                district_id, fetched_at, source,
                sample_count, rain_past24,
                rain_next24, rain_next72,
                humidity, temperature, soil_moisture,
                hourly_json, raw_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (

            did,
            summary["fetched_at"],
            summary["source"],
            len(points),

            summary["rainfall"]["previous_24h_modelled_mm"],
            summary["rainfall"]["next_24h_forecast_mm"],
            summary["rainfall"]["next_72h_forecast_mm"],

            summary["current"]["humidity_percent"],
            summary["current"]["temperature_c"],
            summary["current"]["soil_moisture_m3m3"],

            json.dumps(summary["hourly"]),
            json.dumps(summary)
        ))

    return summary


# --------------------------------------------------
# WEBSITE
# --------------------------------------------------

@app.get("/")
def home():
    return render_template("index.html")


# --------------------------------------------------
# HEALTH CHECK
# --------------------------------------------------

@app.get("/api/health")
def health():

    with connect() as c:

        count = c.execute(
            "SELECT COUNT(*) n FROM districts"
        ).fetchone()["n"]

    return jsonify({

        "status": "ok",
        "database": "connected",
        "districts_loaded": count,
        "weather_provider": "Open-Meteo"

    })


# --------------------------------------------------
# DISTRICT SEARCH
# --------------------------------------------------

@app.get("/api/districts")
def districts():

    q = (
        request.args.get("q") or ""
    ).lower().strip()

    state = (
        request.args.get("state") or ""
    ).lower().strip()

    with connect() as c:

        rows = c.execute("""
            SELECT id, name, state,
            centroid_lat, centroid_lon
            FROM districts
            ORDER BY state, name
        """).fetchall()

    result = [

        dict(row)
        for row in rows

        if (
            not q
            or q in row["name"].lower()
            or q in row["state"].lower()
        )

        and (
            not state
            or state == row["state"].lower()
        )
    ]

    return jsonify({

        "districts": result,
        "count": len(result)

    })


# --------------------------------------------------
# DISTRICT BOUNDARIES
# --------------------------------------------------

@app.get("/api/boundaries")
def boundaries():

    with connect() as c:

        rows = c.execute("""
            SELECT id, name, state, geometry_json
            FROM districts
            ORDER BY state, name
        """).fetchall()

    return jsonify({

        "type": "FeatureCollection",

        "features": [

            {
                "type": "Feature",
                "id": row["id"],

                "properties": {
                    "id": row["id"],
                    "district": row["name"],
                    "state": row["state"]
                },

                "geometry": json.loads(
                    row["geometry_json"]
                )
            }

            for row in rows
        ]

    })


# --------------------------------------------------
# MONITOR DISTRICT
# --------------------------------------------------

@app.post("/api/monitor/<path:district_id>")
def monitor(district_id):

    try:

        return jsonify(
            district_summary(district_id)
        )

    except KeyError as e:

        return jsonify({
            "error": str(e)
        }), 404

    except requests.RequestException as e:

        return jsonify({

            "error": "Weather API request failed.",
            "detail": str(e)

        }), 502

    except Exception as e:

        app.logger.exception(
            "Monitor failed"
        )

        return jsonify({

            "error": "Could not process district weather data.",
            "detail": str(e)

        }), 500


# --------------------------------------------------
# MONITORING HISTORY
# --------------------------------------------------

@app.get("/api/history/<path:district_id>")
def history(district_id):

    with connect() as c:

        rows = c.execute("""
            SELECT id, fetched_at, source,
            sample_count, rain_past24,
            rain_next24, rain_next72,
            humidity, temperature, soil_moisture

            FROM observations

            WHERE district_id = ?

            ORDER BY id DESC

            LIMIT 50
        """, (district_id,)).fetchall()

    return jsonify({

        "history": [
            dict(row) for row in rows
        ]

    })


# --------------------------------------------------
# DASHBOARD SUMMARY
# --------------------------------------------------

@app.get("/api/summary")
def summary():

    with connect() as c:

        district_count = c.execute(
            "SELECT COUNT(*) n FROM districts"
        ).fetchone()["n"]

        observation_count = c.execute(
            "SELECT COUNT(*) n FROM observations"
        ).fetchone()["n"]

        latest = c.execute(
            "SELECT MAX(fetched_at) t FROM observations"
        ).fetchone()["t"]

    return jsonify({

        "districts": district_count,
        "snapshots": observation_count,
        "last_update": latest

    })


# --------------------------------------------------
# IMPORT DISTRICT BOUNDARIES
# --------------------------------------------------

@app.post("/api/admin/import-boundaries")
def import_boundaries():

    if "file" not in request.files:

        return jsonify({
            "error": "Select a GeoJSON or ZIP file."
        }), 400

    uploaded_file = request.files["file"]

    filename = (
        uploaded_file.filename or ""
    ).lower()

    raw = uploaded_file.read()

    try:

        if filename.endswith(".zip"):

            with zipfile.ZipFile(
                io.BytesIO(raw)
            ) as archive:

                names = [

                    name for name in archive.namelist()

                    if name.lower().endswith(
                        (".geojson", ".json")
                    )

                    and not name.startswith("__MACOSX/")
                ]

                if not names:
                    raise ValueError(
                        "ZIP has no GeoJSON file."
                    )

                obj = json.loads(
                    archive.read(names[0]).decode(
                        "utf-8-sig"
                    )
                )

        else:

            obj = json.loads(
                raw.decode("utf-8-sig")
            )

        count = load_geojson_obj(obj)

        return jsonify({

            "imported": count,

            "message": (
                f"Imported {count} district polygons."
            )

        })

    except Exception as e:

        app.logger.exception(
            "Boundary import failed"
        )

        return jsonify({
            "error": str(e)
        }), 400


# --------------------------------------------------
# EXPORT DISTRICT HISTORY
# --------------------------------------------------

@app.get("/api/export/<path:district_id>")
def export_history(district_id):

    with connect() as c:

        rows = c.execute("""
            SELECT fetched_at, sample_count,
            rain_past24, rain_next24,
            rain_next72, humidity,
            temperature, soil_moisture

            FROM observations

            WHERE district_id = ?

            ORDER BY id
        """, (district_id,)).fetchall()

    return jsonify({

        "district_id": district_id,

        "records": [
            dict(row) for row in rows
        ]

    })


# --------------------------------------------------
# APPLICATION STARTUP
# --------------------------------------------------

# Create database tables only.
# District boundaries are imported separately.
# Do not download the entire district dataset at startup.

init_db()


if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "5000")),
        debug=False
    )
