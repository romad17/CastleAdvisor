"""Turn the raw Overpass exports in source/ into the small files the site loads.

Usage:  python tools/build_data.py

Reads   source/<country>.geojson
Writes  data/<country>.json    castles of one country, only the fields shown
        data/countries.json    list of available countries and their bounds
        data/search.json       every castle name, so search covers all countries
"""

import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "source"
OUT = ROOT / "data"

# Only needed where the file name is not simply the country name.
COUNTRY_NAMES = {
    "uk": "United Kingdom",
    "czech": "Czech Republic",
    "bosnia": "Bosnia and Herzegovina",
}

TYPES = {
    "palace": "palace",
    "stately": "stately",
    "castle": "stately",
    "chateau": "stately",
    "defensive": "defensive",
    "tower": "defensive",
    "towerhouse": "defensive",
    "tower_house": "defensive",
    "gate_house": "defensive",
    "motte": "defensive",
    "motte_and_bailey": "defensive",
    "medieval": "defensive",
    "fortification": "defensive",
    "fortress": "fortress",
    "citadel": "fortress",
    "castrum": "fortress",
    "hillfort": "fortress",
    "manor": "manor",
    "mansion": "manor",
    "maison": "manor",
}

# "visit" is about visiting the castle itself, so it wins over "access".
VISIT = {
    "entrance": "public",
    "guided_tour": "public",
    "free": "public",
    "yes": "public",
    "from_outside": "limited",
    "booking": "limited",
    "during_performance": "limited",
    "no": "private",
    "not even from outside": "private",
}
ACCESS = {
    "yes": "public",
    "permissive": "public",
    "customers": "public",
    "public": "public",
    "permit": "limited",
    "appointment": "limited",
    "private": "private",
    "no": "private",
}

# Output key -> OSM tag, for values that are copied unchanged.
COPIED = {
    "summary": "wikipedia_summary",
    "condition": "condition",
    "year": "start_date",
    "arch": "building:architecture",
    "heritage": "heritage",
    "heritageBy": "heritage:operator",
    "amenity": "amenity",
    "office": "office",
    "tourism": "tourism",
    "access": "access",
    "visit": "visit",
    "hours": "opening_hours",
    "fee": "fee",
    "wheelchair": "wheelchair",
}


def castle_type(p):
    for part in p.get("castle_type", "").lower().split(";"):
        if part.strip() in TYPES:
            return TYPES[part.strip()]
    if p.get("historic") in ("fortress", "fort", "citadel"):
        return "fortress"
    if "palace" in (p.get("historic"), p.get("building")):
        return "palace"
    return "other"


def only_building(p):
    """True for castles that are not tagged as historic, only as a building."""
    historic = ("castle", "fortress", "palace")
    return (
        p.get("building") in ("castle", "palace")
        and p.get("historic") not in historic
        and "castle_type" not in p
        and p.get("ruins") not in historic
    )


def access_category(p):
    return (
        VISIT.get(p.get("visit", "").lower())
        or ACCESS.get(p.get("access", "").lower())
        or "unknown"
    )


def is_ruin(p):
    return p.get("ruins", "no") != "no" or p.get("historic") == "ruins"


def has_latin(text):
    return any("LATIN" in unicodedata.name(c, "") for c in text)


def names(p):
    """Return (display name, other names worth showing or searching)."""
    name = p.get("name", "")
    english = p.get("name:en", "")
    if english and not has_latin(name):
        shown = english
    else:
        shown = name
    if not shown:
        translated = [v for k, v in p.items() if re.fullmatch(r"name:[a-z]{2,3}", k)]
        fallbacks = [p.get(k) for k in ("loc_name", "old_name", "addr:housename")]
        shown = next((n for n in translated + fallbacks if n), "")

    others = []
    for key in ("name", "name:en", "name:de", "alt_name"):
        for value in p.get(key, "").split(";"):
            value = value.strip()
            if value and value != shown and value not in others:
                others.append(value)
    return shown, others


def website(p):
    raw = p.get("website") or p.get("contact:website") or p.get("url") or ""
    found = re.search(r"https?://\S+", raw)
    if found:
        return found.group().split(";http")[0]
    if re.match(r"[\w-]+(\.[\w-]+)+(/\S*)?$", raw):
        # Not https: several of these sites only answer on http, and the ones
        # that support https redirect to it.
        return "http://" + raw
    return ""


def image(p):
    """Return (Wikimedia Commons file name, other direct image URL)."""
    commons = p.get("wikimedia_commons", "")
    raw = p.get("image", "")
    for value in (raw, commons):
        if value.startswith("File:"):
            return value[5:].replace("_", " "), ""

    url = urlsplit(raw)
    path = unquote(url.path)
    if url.netloc == "upload.wikimedia.org" and "/commons/" in path:
        found = re.search(r"/commons/(?:thumb/)?\w/\w\w/([^/]+)", path)
        if found:
            return found.group(1).replace("_", " "), ""
    if re.search(r"(wikimedia|wikipedia|wikidata)\.org$", url.netloc):
        title = parse_qs(url.query).get("title", [""])[0]
        for text in (unquote(url.fragment), title, path):
            found = re.search(r"(?:File|Datei):(.+)", text)
            if found:
                return found.group(1).replace("_", " "), ""
        return "", ""
    if re.search(r"\.(jpe?g|png|webp)$", path, re.I) and "index.php" not in path:
        return "", re.sub("^http:", "https:", raw)
    return "", ""  # a web page about a photo, not a photo


def address(p):
    street = p.get("addr:street") or p.get("addr:place") or ""
    line1 = f"{street} {p.get('addr:housenumber', '')}".strip() if street else ""
    line2 = f"{p.get('addr:postcode', '')} {p.get('addr:city', '')}".strip()
    return ", ".join(x for x in (line1, line2) if x)


def slug(text):
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def convert(feature, country):
    p = feature["properties"]
    lon, lat = feature["geometry"]["coordinates"]
    name, others = names(p)
    commons_file, image_url = image(p)
    wiki = re.split(r";(?=[a-z]{2,3}:)", p.get("wikipedia", ""))[0]
    wiki = re.sub(r"^([a-z-]+:)\1+", r"\1", wiki)  # "ar:ar:Title" -> "ar:Title"
    category = p.get("wikimedia_commons", "")

    castle = {
        "id": feature.get("id")
        or p.get("@id")
        or f"{country}/{slug(name) or f'{lat:.5f},{lon:.5f}'}",
        "lat": round(lat, 5),
        "lon": round(lon, 5),
        "name": name,
        "others": others,
        "type": castle_type(p),
        "cat": access_category(p),
        "ruin": is_ruin(p),
        "moated": p.get("moated") == "yes",
        "wiki": wiki if ":" in wiki else "",
        "wikidata": p.get("wikidata", "").split(";")[0].strip(),
        "file": commons_file,
        "image": image_url,
        "category": category if category.startswith("Category:") else "",
        "web": website(p),
        "address": address(p),
    }
    castle.update({key: p.get(tag) for key, tag in COPIED.items()})
    return {k: v for k, v in castle.items() if v}, p.get("addr:city", "")


def write(path, rows):
    """One row per line, so git diffs stay readable."""
    lines = (json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows)
    path.write_text("[\n" + ",\n".join(lines) + "\n]\n", encoding="utf-8", newline="\n")


def main():
    OUT.mkdir(exist_ok=True)
    countries, search, seen = [], [], set()

    for source in sorted(SOURCE.glob("*.geojson")):
        key = source.stem
        features = json.loads(source.read_text(encoding="utf-8-sig"))["features"]
        known = {
            f["properties"].get("wikidata")
            for f in features
            if not only_building(f["properties"])
        }
        castles = []
        for feature in features:
            p = feature["properties"]
            if only_building(p) and p.get("wikidata") in known:
                continue  # the castle is also mapped as a whole
            castle, city = convert(feature, key)
            if castle["id"] in seen:  # border castles can be in two exports
                continue
            seen.add(castle["id"])
            castles.append(castle)
            search.append(
                [
                    castle["id"],
                    castle.get("name", ""),
                    castle.get("others", []),
                    len(countries),
                    city,
                    int("wiki" in castle or "wikidata" in castle),
                ]
            )
        if not castles:
            print(f"{key}: no castles, skipped")
            continue

        write(OUT / f"{key}.json", castles)
        lats = [c["lat"] for c in castles]
        lons = [c["lon"] for c in castles]
        countries.append(
            {
                "name": COUNTRY_NAMES.get(key, key.replace("_", " ").title()),
                "file": f"data/{key}.json",
                "bounds": [[min(lats), min(lons)], [max(lats), max(lons)]],
            }
        )
        print(f"{key}: {len(castles)} castles")

    write(OUT / "countries.json", countries)
    write(OUT / "search.json", search)


if __name__ == "__main__":
    main()
