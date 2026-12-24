# CastleAdvisor

A map of castles built on OpenStreetMap data: <https://ca.dreyer.bz>

It is a static site: `index.html` plus the files in `data/`.

## Add or update a country

1. Run `python tools/fetch_osm.py malta italy` to download those countries into `source/`. Without names, it downloads every country in its list that is not in `source/` yet. To add a country, first add its name and ISO code to `COUNTRIES` in the script.
2. Run `python tools/build_data.py`.
3. Commit both `source/` and `data/`.

The country then appears on the map and in search. The scripts need Python 3 and curl. Do not edit `data/` by hand, because the build overwrites it. If a file name is not the country's name, add it to `COUNTRY_NAMES` in `tools/build_data.py`.

You can also export a country yourself from [Overpass Turbo](https://overpass-turbo.eu/), using `out center` so every castle is a point, and save it as `source/<country>.geojson`. Austria, Israel, Lebanon, Romania, Switzerland and the United Kingdom were made by hand, so `fetch_osm.py` does not touch them.

## Run it locally

Browsers block data loading from `file://`, so use a local server:

    python -m http.server

Then open <http://localhost:8000>.

Castle data © OpenStreetMap contributors, available under the ODbL.
