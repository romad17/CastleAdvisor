"""Download castles from OpenStreetMap into source/<country>.geojson.

Usage:  python tools/fetch_osm.py              countries not in source/ yet
        python tools/fetch_osm.py malta italy  these, replacing what is there
        python tools/fetch_osm.py --walls ...  city walls, gates and towers
                                               instead, into source/walls/

Run tools/build_data.py afterwards.

The data comes from QLever (https://qlever.dev), a copy of OpenStreetMap run by
the University of Freiburg. It answers in seconds, where the public Overpass
servers are often overloaded. Needs curl, which Windows, macOS and Linux have.
"""

import csv
import io
import json
import re
import subprocess
import sys
import time
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "source"
SERVER = "https://qlever.dev/api/osm-planet"

# Castles for these were exported by hand, so only their walls are fetched.
BY_HAND = {
    "austria": "AT", "israel": "IL", "lebanon": "LB", "romania": "RO",
    "switzerland": "CH", "uk": "GB",
}
# File name -> ISO country code. Iceland is missing because OpenStreetMap has no
# castles there.
COUNTRIES = {
    "albania": "AL", "andorra": "AD", "belarus": "BY", "belgium": "BE",
    "bosnia": "BA", "bulgaria": "BG", "croatia": "HR", "cyprus": "CY",
    "czech": "CZ", "denmark": "DK", "estonia": "EE", "finland": "FI",
    "france": "FR", "germany": "DE", "greece": "GR", "hungary": "HU",
    "ireland": "IE", "italy": "IT", "kosovo": "XK",
    "latvia": "LV", "liechtenstein": "LI", "lithuania": "LT",
    "luxembourg": "LU", "malta": "MT", "moldova": "MD", "monaco": "MC",
    "montenegro": "ME", "netherlands": "NL", "north_macedonia": "MK",
    "norway": "NO", "poland": "PL", "portugal": "PT", "san_marino": "SM",
    "serbia": "RS", "slovakia": "SK", "slovenia": "SI", "spain": "ES",
    "sweden": "SE", "ukraine": "UA", "vatican": "VA",
}

# Europe with the Azores and Canaries, but without overseas territories such as
# Guadeloupe: south, west, north, east.
AREA = (27, -32, 72, 45)

KEY = "https://www.openstreetmap.org/wiki/Key:"
PREFIXES = f"""
PREFIX osmkey: <{KEY}>
PREFIX geo: <http://www.opengis.net/ont/geosparql#>
PREFIX geof: <http://www.opengis.net/def/function/geosparql/>
PREFIX qlss: <https://qlever.cs.uni-freiburg.de/spatialSearch/>
"""
# What counts as a castle. Some, like Versailles, are only tagged as a building;
# those must have a Wikidata item, because the rest are mostly wings and
# outbuildings. QLever fails with an internal error if the UNIONs are written
# with VALUES instead.
CASTLES = """
        { ?castle osmkey:historic "castle" } UNION { ?castle osmkey:historic "fortress" }
        UNION { ?castle osmkey:historic "palace" } UNION { ?castle osmkey:castle_type ?type }
        UNION { ?castle osmkey:ruins "castle" } UNION { ?castle osmkey:ruins "fortress" }
        UNION { ?castle osmkey:building "palace" . ?castle osmkey:wikidata ?item }
        UNION { ?castle osmkey:building "castle" . ?castle osmkey:wikidata ?item }
"""
WALLS = """
        { ?castle osmkey:historic "citywalls" } UNION { ?castle osmkey:barrier "city_wall" }
        UNION { ?castle osmkey:historic "city_gate" } UNION { ?castle osmkey:building "city_gate" }
        UNION { ?castle osmkey:historic "tower" } UNION { ?castle osmkey:tower:type "defensive" }
"""
# Every such place that lies in or touches the country
PLACES = """
SELECT DISTINCT ?castle (geof:envelope(?shape) AS ?box) WHERE {
  ?country osmkey:ISO3166-1 "%s" ; osmkey:boundary "administrative" ; osmkey:admin_level 2 ;
           geo:hasGeometry/geo:asWKT ?border .
  SERVICE qlss: {
    _:config qlss:algorithm qlss:libspatialjoin ; qlss:joinType qlss:intersects ;
             qlss:left ?border ; qlss:right ?shape ; qlss:payload ?castle .
    {
      { SELECT DISTINCT ?castle WHERE {
        %s
      } }
      ?castle geo:hasGeometry/geo:asWKT ?shape
    }
  }
}
"""
TAGS = """
SELECT ?castle ?key ?value WHERE {
  VALUES ?castle { %s }
  ?castle ?key ?value . FILTER(STRSTARTS(STR(?key), STR(osmkey:)))
}
"""
BATCH = 2000  # castles per tag query


def query(sparql):
    for _ in range(10):
        result = subprocess.run(
            ["curl", "-sS", "--fail-with-body", "--max-time", "120",
             "-A", "castle-map-export/1.0", "-H", "Accept: text/csv",
             "--data-urlencode", "query@-", SERVER],
            input=(PREFIXES + sparql).encode(), capture_output=True,
        )
        text = result.stdout.decode("utf-8", errors="replace")
        if not result.returncode:
            return list(csv.reader(io.StringIO(text, newline="")))[1:]
        # The server allows 30 seconds of query time per minute
        wait = re.search(r"retry in (\d+)s", text)
        if not wait:
            break
        time.sleep(int(wait.group(1)) + 1)
    raise RuntimeError((result.stderr.decode(errors="replace") + text)[:300])


def osm_id(url):
    """https://www.openstreetmap.org/way/123 -> way/123"""
    return "/".join(url.split("/")[-2:])


def fetch(code, tags_wanted):
    centers = {}
    for castle, box in query(PLACES % (code, tags_wanted)):
        numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", box)]
        lons, lats = numbers[::2], numbers[1::2]
        lat, lon = (min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2
        if AREA[0] <= lat <= AREA[2] and AREA[1] <= lon <= AREA[3]:
            centers[osm_id(castle)] = [round(lon, 7), round(lat, 7)]

    if not centers:
        raise RuntimeError("nothing found, so no file was written")

    tags = {castle: {} for castle in centers}
    ids = sorted(centers)
    for start in range(0, len(ids), BATCH):
        batch = " ".join(f"<https://www.openstreetmap.org/{i}>" for i in ids[start : start + BATCH])
        for castle, key, value in query(TAGS % batch):
            tags[osm_id(castle)][key.removeprefix(KEY)] = value

    return [
        {
            "type": "Feature",
            "properties": {"@id": castle, **dict(sorted(tags[castle].items()))},
            "geometry": {"type": "Point", "coordinates": centers[castle]},
            "id": castle,
        }
        for castle in ids
    ]


def main():
    walls = "--walls" in sys.argv
    countries = COUNTRIES | BY_HAND if walls else COUNTRIES
    folder = SOURCE / "walls" if walls else SOURCE
    folder.mkdir(exist_ok=True)
    names = [n for n in sys.argv[1:] if n != "--walls"] or [
        n for n in countries if not (folder / f"{n}.geojson").exists()
    ]
    unknown = [n for n in names if n not in countries]
    if unknown:
        sys.exit(f"Not in the country list: {', '.join(unknown)}")

    failed = []
    for name in names:
        try:
            features = fetch(countries[name], WALLS if walls else CASTLES)
        except RuntimeError as err:
            print(f"{name}: {err}", flush=True)
            failed.append(name)
            continue
        geojson = {
            "type": "FeatureCollection",
            "generator": "tools/fetch_osm.py, from qlever.dev",
            "copyright": "The data included in this document is from www.openstreetmap.org. "
            "The data is made available under ODbL.",
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "features": features,
        }
        text = json.dumps(geojson, ensure_ascii=False, indent=1)
        (folder / f"{name}.geojson").write_text(text, encoding="utf-8", newline="\n")
        print(f"{name}: {len(features)} places", flush=True)
    if failed:
        sys.exit(f"Failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
