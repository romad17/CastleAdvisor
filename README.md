# CastleAdvisor

A map of castles built on OpenStreetMap data: <https://ca.dreyer.bz>

It is a static site: `index.html` plus the files in `data/`.

## Add or update a country

1. Export the castles from [Overpass Turbo](https://overpass-turbo.eu/) as GeoJSON, using `out center` so every castle is a point.
2. Save the export as `source/<country>.geojson`.
3. Run `python tools/build_data.py` (Python 3, no packages needed).
4. Commit both `source/` and `data/`.

The country then appears on the map and in search. Do not edit `data/` by hand, because the script overwrites it. If the file name is not the country's name, add it to `COUNTRY_NAMES` in the script.

## Run it locally

Browsers block data loading from `file://`, so use a local server:

    python -m http.server

Then open <http://localhost:8000>.

Castle data © OpenStreetMap contributors, available under the ODbL.
