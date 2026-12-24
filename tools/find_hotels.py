"""Find hotels that are mapped as a separate place inside a castle.

Usage:  python tools/find_hotels.py

Writes source/hotels.json: OpenStreetMap id of the castle -> its hotel. Castles
that are tagged as a hotel themselves are not in there; tools/build_data.py
recognises those from their tags. Run that script afterwards.
"""

import json
import re

from fetch_osm import SOURCE, osm_id, query

# "contains" needs the outline of the castle, so castles that are only a point
# on the map cannot be matched.
INSIDE = """
PREFIX osmcontact: <https://www.openstreetmap.org/wiki/Key:contact:>
SELECT ?castle ?hotel ?kind ?name ?web ?web2 ?castlename WHERE {
  ?castle osmkey:historic "castle" ; geo:hasGeometry/geo:asWKT ?area .
  SERVICE qlss: {
    _:config qlss:algorithm qlss:libspatialjoin ; qlss:joinType qlss:contains ;
             qlss:left ?area ; qlss:right ?spot ; qlss:payload ?hotel .
    { ?hotel osmkey:tourism "%s" . ?hotel geo:hasGeometry/geo:asWKT ?spot }
  }
  BIND("%s" AS ?kind)
  OPTIONAL { ?hotel osmkey:name ?name }
  OPTIONAL { ?hotel osmkey:website ?web }
  OPTIONAL { ?hotel osmcontact:website ?web2 }
  OPTIONAL { ?castle osmkey:name ?castlename }
}
"""


def words(name):
    common = {"hotel", "castle", "schloss", "burg", "château", "chateau", "castello", "the", "restaurant"}
    return {w for w in re.findall(r"\w{4,}", name.lower()) if w not in common}


def main():
    inside, castle_names = {}, {}
    for kind in ("hotel", "guest_house", "hostel"):
        rows = query(INSIDE % (kind, kind))
        print(f"{kind}: {len(rows)} inside castles", flush=True)
        for castle, hotel, kind_, name, web, web2, castle_name in rows:
            if castle != hotel:
                entry = {"kind": kind_, "name": name, "web": web or web2}
                inside.setdefault(osm_id(castle), {})[hotel] = {k: v for k, v in entry.items() if v}
                castle_names[osm_id(castle)] = castle_name

    hotels = {}
    for castle, found in sorted(inside.items()):
        found = list(found.values())
        same = [h for h in found if words(h.get("name", "")) & words(castle_names[castle])]
        # Some outlines cover a whole old town. With several hotels inside,
        # only trust one that carries the name of the castle.
        if same:
            hotels[castle] = same[0]
        elif len(found) <= 2:
            hotels[castle] = found[0]

    text = json.dumps(hotels, ensure_ascii=False, indent=0, sort_keys=True)
    (SOURCE / "hotels.json").write_text(text + "\n", encoding="utf-8", newline="\n")
    print(f"{len(hotels)} castles with a hotel inside, {len(inside) - len(hotels)} left out as unclear")


if __name__ == "__main__":
    main()
