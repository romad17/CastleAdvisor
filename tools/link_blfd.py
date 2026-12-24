"""Find the Bavarian Monument Atlas page of each Bavarian castle, wall and tower.

Usage:  python tools/link_blfd.py

Writes source/blfd.json: OpenStreetMap id -> internal page number of the Atlas.
Only places that are not in that file yet are looked up. To look everything up
again, for example because links stopped working, delete the file first.
Run tools/build_data.py afterwards.

The official monument number comes from OpenStreetMap or else Wikidata. The
Atlas has its own page numbers, so each one needs a request; they are sent
slowly, about one per second. Nothing but the page number is stored, because
the texts belong to the Bayerisches Landesamt für Denkmalpflege.
"""

import json
import re
import subprocess
import time
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "source"
LINKS = SOURCE / "blfd.json"
ATLAS = "https://geoportal.bayern.de/denkmalatlas/denkmalservice/v1/denkmal/preview/byaktennummer/"
WIKIDATA = "https://www.wikidata.org/w/api.php?action=wbgetentities&props=claims&format=json&ids="
NUMBER = re.compile(r"D-\d-\d+(?:-\d+)+")
BAVARIA = (47.2, 8.9, 50.6, 13.9)  # south, west, north, east

MAIN = {"Burg", "Schloss", "Burgruine", "Ruine", "Residenz", "Palais", "Herrenhaus",
        "Stadtmauer", "Stadtbefestigung", "Stadttor", "Stadtturm", "Torturm", "Wehrturm"}


def get_json(url):
    for wait in (15, 30, 60, 0):
        result = subprocess.run(
            ["curl", "-sSL", "--fail", "--compressed", "--max-time", "30",
             "-A", "castle-map-export/1.0", url],
            capture_output=True,
        )
        if not result.returncode:
            return json.loads(result.stdout.decode("utf-8"))
        error = result.stderr.decode(errors="replace").strip()
        if not re.search(r"error: (429|50\d)", error):
            break
        time.sleep(wait)  # the server is busy or wants us to slow down
    raise RuntimeError(error)


def monument_numbers():
    """OpenStreetMap id -> monument number"""
    numbers, ask = {}, {}
    for path in (SOURCE / "germany.geojson", SOURCE / "walls" / "germany.geojson"):
        if not path.exists():
            continue
        for feature in json.loads(path.read_text(encoding="utf-8"))["features"]:
            p = feature["properties"]
            lon, lat = feature["geometry"]["coordinates"]
            found = NUMBER.search(p.get("ref:BLfD", ""))
            if found:
                numbers[feature["id"]] = found.group()
            elif (
                re.fullmatch(r"Q\d+", p.get("wikidata", ""))
                and BAVARIA[0] <= lat <= BAVARIA[2]
                and BAVARIA[1] <= lon <= BAVARIA[3]
            ):
                ask.setdefault(p["wikidata"], []).append(feature["id"])

    items = sorted(ask)
    print(f"{len(numbers)} numbers in OpenStreetMap, asking Wikidata about {len(items)}", flush=True)
    for start in range(0, len(items), 50):
        entities = get_json(WIKIDATA + "|".join(items[start : start + 50]))["entities"]
        for item, entity in entities.items():
            for claim in entity.get("claims", {}).get("P4244", []):
                value = claim["mainsnak"].get("datavalue", {}).get("value", "")
                if NUMBER.fullmatch(value) and item in ask:
                    for place in ask[item]:
                        numbers.setdefault(place, value)
        time.sleep(2)
    return numbers


def best_page(results):
    """A monument can have several pages, such as the castle and its walls."""

    def score(result):
        words = set(re.split(r",\s*", result.get("funktion") or ""))
        text = " ".join(words).lower()
        return (
            bool(words & MAIN),
            "burg" in text or "schlo" in text or "stadt" in text,
            result["objtyp"] == "bau",
        )

    return max(results, key=score, default=None)  # the first one, if they are equal


def main():
    links = json.loads(LINKS.read_text(encoding="utf-8")) if LINKS.exists() else {}
    numbers = {k: v for k, v in monument_numbers().items() if k not in links}
    print(f"{len(numbers)} places to look up", flush=True)

    pages, errors = {}, 0
    for place, number in sorted(numbers.items()):
        if number not in pages:
            try:
                found = best_page(get_json(ATLAS + number))
                errors = 0
            except (RuntimeError, ValueError) as err:
                if "error: 404" in str(err):  # not in the Atlas
                    pages[number] = links[place] = None
                    continue
                print(f"{number}: {err}", flush=True)
                errors += 1
                if errors >= 10:
                    print("Too many errors, stopping. Run again later.")
                    break
                continue
            finally:
                time.sleep(1)
            if len(pages) % 50 == 49:
                save(links)
            pages[number] = {"page": int(found["koid"]), "type": found["objtyp"]} if found else None
        links[place] = pages[number]  # null: the Atlas does not have it
    save(links)
    print(f"{sum(v is not None for v in links.values())} of {len(links)} have a page")


def save(links):
    LINKS.write_text(json.dumps(links, indent=0, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
