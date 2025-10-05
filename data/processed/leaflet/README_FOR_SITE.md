Leaflet Integration Guide
=========================

This folder contains pre-generated assets to display a map on an existing HTML + CSS + JavaScript + Leaflet website.

Files
-----
- `blooming_points.geojson`: Centroids per date with vegetation statistics
- `blooming_changes.geojson`: Significant change markers (blooming events)
- `timeseries.json`: Arrays for building charts in JS
- `model_summary.json`: Model metadata and top features

How to integrate
----------------
1) Copy the four files into your site's public data path, e.g. `public/data/`.
2) In your HTML (after you initialize a Leaflet map), add:

```html
<!-- Base layer -->
<script>
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 18 }).addTo(map);

  // Blooming points by date
  fetch('data/blooming_points.geojson')
    .then(r => r.json())
    .then(geo => L.geoJSON(geo, {
      pointToLayer: (f, latlng) => L.circleMarker(latlng, { radius: 5, color: '#1e88e5', fillOpacity: 0.7 }),
      onEachFeature: (f, layer) => {
        const p = f.properties;
        layer.bindPopup(`<b>Date:</b> ${p.date}<br><b>Mean NIR:</b> ${(+p.mean_nir).toFixed(2)}`);
      }
    }).addTo(map));

  // Significant changes (blooming events)
  fetch('data/blooming_changes.geojson')
    .then(r => r.json())
    .then(geo => L.geoJSON(geo, {
      filter: f => f.properties.is_significant,
      pointToLayer: (f, latlng) => L.circleMarker(latlng, { radius: 6, color: '#e53935', fillOpacity: 0.9 })
    }).addTo(map));

  // Optional: time series/model info for charts/UIs
  // fetch('data/timeseries.json').then(r => r.json()).then(console.log);
  // fetch('data/model_summary.json').then(r => r.json()).then(console.log);
</script>
```

Notes
-----
- Serve the site via HTTP (not `file://`). Any static server is fine.
- Adjust `fetch('data/...')` paths to match where you placed the files.
- Coordinates are WGS84 (EPSG:4326), ready for Leaflet.

Packaging to send
-----------------
Send only this folder to your web team or friend:

```
data/processed/leaflet/
  ├─ blooming_points.geojson
  ├─ blooming_changes.geojson
  ├─ timeseries.json
  ├─ model_summary.json
  └─ README_FOR_SITE.md (this file)
```

Windows: create a ZIP from PowerShell (run inside the project root):

```
Compress-Archive -Path "data/processed/leaflet/*" -DestinationPath "leaflet_assets.zip" -Force
```

Then share `leaflet_assets.zip` with your friend and tell them to extract into their site's `public/data/` (or equivalent) and include the snippet above.


