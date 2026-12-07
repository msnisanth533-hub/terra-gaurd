
let map, layer, selected = null, districtRows = [];

const $ = id => document.getElementById(id);

async function api(url, opts = {}) {
    const response = await fetch(url, opts);
    const data = await response.json();

    if (!response.ok) {
        throw new Error(data.error || "Request failed");
    }

    return data;
}

function fmt(value, unit = "") {
    return value === null || value === undefined
        ? "—"
        : `${value}${unit}`;
}

function initMap() {
    map = L.map("map").setView([22.5, 82.5], 4);

    L.tileLayer(
        "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
        {
            maxZoom: 18,
            attribution: "© OpenStreetMap"
        }
    ).addTo(map);
}

function choose(id, name, state) {
    selected = { id, name, state };

    $("districtTitle").textContent = name;
    $("districtState").textContent = state;

    $("monitor").disabled = false;
    $("historyBtn").disabled = false;

    loadHistory();
}

async function loadDistricts() {
    const data = await api("/api/districts");

    districtRows = data.districts;

    $("districtCount").textContent = data.count;

    renderResults(districtRows.slice(0, 100));

    $("mapHint").textContent = data.count
        ? `${data.count} district polygons available.`
        : "No boundaries loaded. Import official district GeoJSON.";
}

function renderResults(rows) {
    $("results").innerHTML = rows.length
        ? rows.map((item, index) => `
            <button class="result" data-index="${index}">
                <b>${esc(item.name)}</b>
                <span>${esc(item.state)}</span>
            </button>
        `).join("")
        : "<p>No matching districts.</p>";

    document.querySelectorAll(".result").forEach((button, index) => {
        button.addEventListener("click", () => {
            const item = rows[index];
            choose(item.id, item.name, item.state);
        });
    });
}

function esc(value) {
    return String(value || "").replace(/[&<>"']/g, char => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;"
    }[char]));
}

async function loadMap() {
    try {
        const geo = await api("/api/boundaries");

        if (layer) {
            map.removeLayer(layer);
        }

        layer = L.geoJSON(geo, {
            style: () => ({
                color: "#3c8d77",
                weight: 1,
                fillColor: "#8bc6ad",
                fillOpacity: 0.35
            }),

            onEachFeature: (feature, polygon) => {
                const properties = feature.properties;

                polygon.bindTooltip(
                    `${properties.district}, ${properties.state}`
                );

                polygon.on("click", () => {
                    choose(
                        properties.id,
                        properties.district,
                        properties.state
                    );
                });
            }
        }).addTo(map);

        if (geo.features.length) {
            map.fitBounds(layer.getBounds(), {
                padding: [8, 8]
            });
        }

        $("mapHint").textContent =
            `Loaded ${geo.features.length} district polygons.`;

    } catch (error) {
        $("mapHint").textContent = error.message;
    }
}

async function monitor() {
    if (!selected) return;

    $("monitor").disabled = true;

    $("loading").textContent =
        "Retrieving weather data for district sample points...";

    try {
        const data = await api(
            "/api/monitor/" + encodeURIComponent(selected.id),
            { method: "POST" }
        );

        $("temp").textContent =
            fmt(data.current.temperature_c, " °C");

        $("humidity").textContent =
            fmt(data.current.humidity_percent, " %");

        $("precip").textContent =
            fmt(data.current.precipitation_mm, " mm");

        $("soil").textContent =
            fmt(data.current.soil_moisture_m3m3, " m³/m³");

        $("past").textContent =
            fmt(data.rainfall.previous_24h_modelled_mm, " mm");

        $("next24").textContent =
            fmt(data.rainfall.next_24h_forecast_mm, " mm");

        $("next72").textContent =
            fmt(data.rainfall.next_72h_forecast_mm, " mm");

        $("source").textContent =
            `${data.source} · ${data.sample_count} spatial sample points · ${new Date(data.fetched_at).toLocaleString()}`;

        $("warning").textContent = data.notice;

        $("loading").textContent =
            "Weather retrieval completed and saved to database.";

        await loadHistory();
        await loadSummary();

    } catch (error) {
        $("loading").textContent = error.message;

    } finally {
        $("monitor").disabled = false;
    }
}

async function loadHistory() {
    if (!selected) return;

    try {
        const data = await api(
            "/api/history/" + encodeURIComponent(selected.id)
        );

        $("history").innerHTML = data.history.length
            ? data.history.map(item => `
                <div class="history-item">
                    <b>${new Date(item.fetched_at).toLocaleString()}</b>
                    <span>
                        Past 24h: ${fmt(item.rain_past24, " mm")}
                        · Next 24h: ${fmt(item.rain_next24, " mm")}
                        · Next 72h: ${fmt(item.rain_next72, " mm")}
                    </span>
                </div>
            `).join("")
            : "No stored observations yet.";

    } catch (error) {
        $("history").textContent = error.message;
    }
}

async function loadSummary() {
    const data = await api("/api/summary");

    $("districtCount").textContent = data.districts;
    $("snapshotCount").textContent = data.snapshots;
}

async function boot() {
    initMap();

    try {
        const health = await api("/api/health");

        $("health").textContent =
            `API online · ${health.districts_loaded} districts loaded`;

        await loadDistricts();
        await loadMap();
        await loadSummary();

    } catch (error) {
        $("health").textContent =
            "Backend connection error: " + error.message;
    }
}

$("search").addEventListener("input", event => {
    const query = event.target.value.toLowerCase().trim();

    const filtered = districtRows.filter(item =>
        (item.name + " " + item.state)
            .toLowerCase()
            .includes(query)
    );

    renderResults(filtered.slice(0, 100));
});

$("monitor").addEventListener("click", monitor);

$("historyBtn").addEventListener("click", loadHistory);

$("reloadMap").addEventListener("click", loadMap);

$("importBtn").addEventListener("click", async () => {
    const file = $("boundaryFile").files[0];

    if (!file) {
        $("importStatus").textContent =
            "Choose a GeoJSON or ZIP file first.";
        return;
    }

    const formData = new FormData();
    formData.append("file", file);

    $("importStatus").textContent = "Importing boundaries...";

    try {
        const data = await api(
            "/api/admin/import-boundaries",
            {
                method: "POST",
                body: formData
            }
        );

        $("importStatus").textContent = data.message;

        await boot();

    } catch (error) {
        $("importStatus").textContent = error.message;
    }
});

boot();
