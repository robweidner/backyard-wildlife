"""Towns and US ZIP codes kept on the station, so setup asks no other computer.

web/places.txt comes from tools/places.py. Every position in it is already rounded
to 0.1 degrees.
"""

import math
import unicodedata
from functools import cached_property

from .server import WEB

FILE = WEB / "places.txt"
SHOWN = 8
SHORT = {"st": "saint", "ft": "fort", "mt": "mount"}


def simple(text):
    """Words in lower case, without accents or signs. St. Louis is saint louis."""
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    words = "".join(c if c.isalnum() else " " for c in text).split()
    return [SHORT.get(word, word) for word in words]


class Places:
    @cached_property
    def rows(self):
        lines = FILE.read_text(encoding="utf-8").splitlines()
        self.zones, self.countries = lines[1].split(" "), lines[2].split("|")
        return lines[3:]

    def place(self, row):
        name, _, region, country, lat, lon, zone, _ = row.split("|")
        country = self.countries[int(country)]
        if country == "United States":
            region, country = region.rpartition(" ")[0] or region, "US"
        elif region == name:
            region = ""
        return {
            "label": ", ".join(p for p in (name, region, country) if p),
            "latitude": int(lat) / 10,
            "longitude": int(lon) / 10,
            "zone": self.zones[int(zone)],
        }

    def search(self, text):
        """The best matches for a town, "town, state" or US ZIP code."""
        words = simple(text[:60])
        if not words:
            return []
        if words[0].isdigit():
            fits = (r for r in self.rows if words[0] in r.rpartition("|")[2].split(" "))
            return [self.place(row) for row in fits][:1]
        first = words[0]
        # A quick look first, because most rows need no more work.
        looks = {first, *(k for k, v in SHORT.items() if v.startswith(first))}
        found = {}
        for row in self.rows:
            name, other, region, country, _ = row.split("|", 4)
            if name.isascii() and not any(x in name.lower() for x in looks):
                continue
            names = [simple(name), simple(other)]
            title = names[0] + names[1]
            if not any(word.startswith(first) for word in title):
                continue
            known = title + simple(f"{region} {self.countries[int(country)]}")
            if all(any(w.startswith(x) for w in known) for x in words):
                place = self.place(row)
                whole = any(n and words[: len(n)] == n for n in names)
                order = (not whole, len(found))
                found.setdefault(place["label"], (order, place))
        best = sorted(found.values(), key=lambda f: f[0])
        return [place for _, place in best][:SHOWN]

    def near(self, latitude, longitude):
        """The closest listed place, to check coordinates that someone typed."""
        lat, lon = round(latitude * 10), round(longitude * 10)
        narrow = max(0.02, math.cos(math.radians(latitude))) ** 2

        def away(row):
            parts = row.split("|", 6)
            east = abs(int(parts[5]) - lon)
            return (int(parts[4]) - lat) ** 2 + min(east, 3600 - east) ** 2 * narrow

        best = min(self.rows, key=away)
        # 60 km or more is not "near" for anyone checking a map.
        return self.place(best) if away(best) < 30 else None
