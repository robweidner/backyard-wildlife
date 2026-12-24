"""Build web/places.txt, the towns and US ZIP codes that setup can find offline.

    python3 -m tools.places FOLDER

FOLDER holds five files from https://download.geonames.org/export/, saved with the
part of their address after export/ and _ for /: dump_cities15000.zip,
dump_cities5000.zip, dump_admin1CodesASCII.txt, dump_countryInfo.txt and
zip_US.zip. The data are from GeoNames under CC BY 4.0. Positions are rounded to
0.1 degrees here, so the station never holds anything finer.
"""

import sys
import zipfile
from collections import defaultdict
from pathlib import Path

from backyard.places import simple

OUT = Path(__file__).resolve().parent.parent / "web/places.txt"
HEAD = "# Towns and US ZIP codes. GeoNames, CC BY 4.0, https://www.geonames.org/. Built by tools/places.py"


def table(folder, name, inner=None):
    if inner:
        with zipfile.ZipFile(folder / name) as archive:
            text = archive.read(inner).decode()
    else:
        text = (folder / name).read_text()
    for line in text.splitlines():
        if line and not line.startswith("#"):
            yield line.split("\t")


def tenth(value):
    return round(float(value) * 10)


def build(folder):
    countries = {
        r[0]: r[4] for r in table(folder, "dump_countryInfo.txt") if len(r) > 4
    }
    regions = {r[0]: r[1] for r in table(folder, "dump_admin1CodesASCII.txt")}
    zones, zone_of = [], {}

    def zone(name):
        if name not in zone_of:
            zone_of[name] = len(zones)
            zones.append(name)
        return zone_of[name]

    cities = []  # people, name, region, country, lat, lon, zone, codes
    states = defaultdict(list)  # US cities, to find the time zone of a ZIP code
    people = {}
    for r in table(folder, "dump_cities5000.zip", "cities5000.txt"):
        if r[8] == "US":
            states[r[10]].append((float(r[4]), float(r[5]), zone(r[17])))
            key = (*simple(r[1]), r[10])
            people[key] = max(people.get(key, 0), int(r[14]))
    for r in table(folder, "dump_cities15000.zip", "cities15000.txt"):
        if r[8] != "US":
            region = regions.get(f"{r[8]}.{r[10]}", "")
            place = (tenth(r[4]), tenth(r[5]), zone(r[17]))
            cities.append((int(r[14]), r[1], region, countries[r[8]], *place, "", r[2]))
    towns = defaultdict(list)
    for r in table(folder, "zip_US.zip", "US.txt"):
        if r[4] and r[9] and r[10]:
            towns[r[2], r[4], tenth(r[9]), tenth(r[10])].append(r[1])
    for (name, state, lat, lon), codes in towns.items():
        near = min(
            states.get(state) or sum(states.values(), []),
            key=lambda s: (s[0] - lat / 10) ** 2 + (s[1] - lon / 10) ** 2,
        )
        full = regions.get("US." + state, state)
        cities.append(
            (
                people.get((*simple(name), state), 0),
                name,
                f"{full} {state}" if full != state else state,
                "United States",
                lat, lon, near[2], " ".join(sorted(codes)), name,
            )
        )  # fmt: skip
    # Of a large town's parts, the one with the most ZIP codes stands for the town.
    cities.sort(key=lambda c: (-c[0], c[1], c[2], -len(c[7]), c[4], c[5]))
    known = sorted({c[3] for c in cities})
    lines = [HEAD, " ".join(zones), "|".join(known)]
    for _, name, region, country, lat, lon, at, codes, plain in cities:
        other = plain if plain != name else ""
        fields = (name, other, region, known.index(country), lat, lon, at, codes)
        lines.append("|".join(map(str, fields)))
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(len(cities), "places,", OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
