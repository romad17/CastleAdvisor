"""Turn the raw Overpass exports in source/ into the small files the site loads.

Usage:  python tools/build_data.py

Reads   source/<country>.geojson        castles
        source/walls/<country>.geojson  city walls, gates and towers
        source/blfd.json        pages in the Bavarian Monument Atlas
        source/hotels.json      hotels inside castles
Writes  data/<country>.json    castles of one country, only the fields shown
        data/walls/<country>.json  the same for walls, gates and towers
        data/countries.json    list of available countries and their bounds
        data/search.json       every castle name, so search covers all countries
"""

import json
import math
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

STAY = ("hotel", "guest_house", "hostel", "motel", "apartment", "chalet")

WALL_TYPES = ("wall", "gate", "tower")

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


def stay(p):
    """The kind of accommodation, if the castle itself is one."""
    if "yes" in (p.get("disused"), p.get("abandoned")):
        return ""
    for kind in p.get("tourism", "").split(";"):
        if kind.strip() in STAY:
            return kind.strip()
    return "hotel" if p.get("building") == "hotel" else ""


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


def load(name):
    path = SOURCE / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


BLFD = load("blfd.json")  # from tools/link_blfd.py
HOTELS = load("hotels.json")  # from tools/find_hotels.py


def blfd_page(place_id):
    """The part of the Bavarian Monument Atlas address that differs."""
    page = BLFD.get(place_id)
    return f"koid={page['page']}&objtyp={page['type']}" if page else ""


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
    castle["blfd"] = blfd_page(castle["id"])
    castle["stay"] = stay(p)
    if not castle["stay"] and castle["id"] in HOTELS:
        hotel = HOTELS[castle["id"]]
        castle["stay"] = hotel["kind"]
        castle["hotel"] = hotel.get("name", "")
        castle["hotelWeb"] = website({"website": hotel.get("web", "")})
    if castle["stay"]:
        # A hotel can also be open to visitors, so keep that as well
        castle["cat2"] = castle["cat"] if castle["cat"] != "unknown" else ""
        castle["cat"] = "hotel"
    castle.update({key: p.get(tag) for key, tag in COPIED.items()})
    return {k: v for k, v in castle.items() if v}, p.get("addr:city", "")


def write(path, rows):
    """One row per line, so git diffs stay readable."""
    lines = (json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows)
    path.write_text("[\n" + ",\n".join(lines) + "\n]\n", encoding="utf-8", newline="\n")


def wall_type(p):
    if "city_gate" in (p.get("historic"), p.get("building")):
        return "gate"
    if p.get("historic") == "citywalls" or p.get("barrier") == "city_wall":
        return "wall"
    if p.get("tower:type", "defensive") in ("defensive", "watchtower"):
        return "tower"
    return ""  # bell towers, water towers and so on


def meters(a, b):
    """Distance between two places, good enough for a few kilometres."""
    north = (a["lat"] - b["lat"]) * 111_320
    east = (a["lon"] - b["lon"]) * 111_320 * math.cos(math.radians(a["lat"]))
    return math.hypot(north, east)


class Nearby:
    """Finds places close to a point without comparing it with all of them."""

    CELL = 0.05  # degrees; more than 2 km everywhere in Europe

    def __init__(self, places):
        self.cells = {}
        for place in places:
            self.cells.setdefault(self.cell(place), []).append(place)

    def cell(self, place):
        return int(place["lat"] // self.CELL), int(place["lon"] // self.CELL)

    def find(self, place, distance):
        row, col = self.cell(place)
        for r in (row - 1, row, row + 1):
            for c in (col - 1, col, col + 1):
                for other in self.cells.get((r, c), ()):
                    if meters(place, other) <= distance:
                        yield other


def groups(places, distance):
    """Split places into groups whose members are linked by short distances."""
    nearby, left = Nearby(places), {p["id"] for p in places}
    for start in places:
        if start["id"] not in left:
            continue
        left.remove(start["id"])
        group, queue = [], [start]
        while queue:
            place = queue.pop()
            group.append(place)
            for other in nearby.find(place, distance):
                if other["id"] in left:
                    left.remove(other["id"])
                    queue.append(other)
        yield group


def merge_walls(pieces, castles):
    """One entry per city wall: OpenStreetMap often has dozens of pieces."""
    by_name = {}
    for piece in pieces:
        name = piece.get("name", "")
        if len(name) < 3:  # sections of a wall can be named "A", "B" and so on
            piece = {k: v for k, v in piece.items() if k != "name"}
            name = ""
        by_name.setdefault(name, []).append(piece)
    unnamed = by_name.pop("", [])

    walls = []
    for same_name in by_name.values():
        walls += groups(same_name, 2000)
    # Pieces without a name belong to a named wall close by, or to a castle
    named = Nearby([piece for wall in walls for piece in wall])
    castle = Nearby(castles)
    unnamed = [
        piece
        for piece in unnamed
        if not any(named.find(piece, 700)) and not any(castle.find(piece, 150))
    ]
    walls += groups(unnamed, 700)

    merged = []
    for wall in walls:
        middle = {
            "lat": sum(p["lat"] for p in wall) / len(wall),
            "lon": sum(p["lon"] for p in wall) / len(wall),
        }
        # Keep the piece with the most information, but put the pin on the
        # piece closest to the middle, so it is on the wall
        best = max(wall, key=lambda p: ("wiki" in p, "wikidata" in p, len(p), p["id"]))
        pin = min(wall, key=lambda p: (meters(p, middle), p["id"]))
        merged.append(best | {"lat": pin["lat"], "lon": pin["lon"]})
    return merged


def read_places(source, seen):
    """Yield (castle, city, raw tags) for everything not in another country."""
    for feature in json.loads(source.read_text(encoding="utf-8-sig"))["features"]:
        castle, city = convert(feature, source.stem)
        if castle["id"] not in seen:  # border castles can be in two exports
            seen.add(castle["id"])
            yield castle, city, feature["properties"]


def build_castles(source, seen, cities):
    places = list(read_places(source, seen))
    known = {p.get("wikidata") for _, _, p in places if not only_building(p)}
    castles = []
    for castle, city, p in places:
        if only_building(p) and p.get("wikidata") in known:
            continue  # the castle is also mapped as a whole
        castles.append(castle)
        cities[castle["id"]] = city
    return castles


def build_walls(source, seen, cities, castles):
    pieces, others = [], []
    if not source.exists():
        return []
    for place, city, p in read_places(source, seen):
        place["type"] = wall_type(p)
        cities[place["id"]] = city
        if place["type"] == "wall":
            pieces.append(place)
        elif place["type"]:
            others.append(place)
    return merge_walls(pieces, castles) + others


def main():
    (OUT / "walls").mkdir(parents=True, exist_ok=True)
    countries, search, seen, cities = [], [], set(), {}

    sources = sorted(SOURCE.glob("*.geojson"))
    castles_in = {s.stem: build_castles(s, seen, cities) for s in sources}
    for key, castles in castles_in.items():
        if not castles:
            print(f"{key}: no castles, skipped")
            continue
        walls = build_walls(SOURCE / "walls" / f"{key}.geojson", seen, cities, castles)
        for castle in castles + walls:
            search.append(
                [
                    castle["id"],
                    castle.get("name", ""),
                    castle.get("others", []),
                    len(countries),
                    cities[castle["id"]],
                    int("wiki" in castle or "wikidata" in castle),
                    *([castle["type"]] if castle["type"] in WALL_TYPES else []),
                ]
            )

        write(OUT / f"{key}.json", castles)
        write(OUT / "walls" / f"{key}.json", walls)
        lats = [c["lat"] for c in castles + walls]
        lons = [c["lon"] for c in castles + walls]
        countries.append(
            {
                "name": COUNTRY_NAMES.get(key, key.replace("_", " ").title()),
                "file": f"data/{key}.json",
                "walls": f"data/walls/{key}.json",
                "bounds": [[min(lats), min(lons)], [max(lats), max(lons)]],
            }
        )
        print(f"{key}: {len(castles)} castles, {len(walls)} walls, gates and towers")

    write(OUT / "countries.json", countries)
    write(OUT / "search.json", search)


if __name__ == "__main__":
    main()
