"""Approximate local conditions from Open-Meteo. Nothing is saved to disk."""

import http.client
import json
import threading
import time

FIELDS = (
    "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,"
    "wind_speed_10m,wind_direction_10m,is_day"
)
MAX_BYTES = 16384
MAX_AGE = 2 * 60 * 60


def _current(payload):
    now = time.time()
    row = payload["current"]
    units = payload["current_units"]
    if (
        type(row["time"]) is not int
        or not now - MAX_AGE < row["time"] <= now
        or units["time"] != "unixtime"
        or type(row["weather_code"]) is not int
        or not 0 <= row["weather_code"] <= 99
        or type(row["is_day"]) is not int
        or row["is_day"] not in (0, 1)
    ):
        raise ValueError("Invalid weather reading")

    def value(field, unit, low, high):
        number = row[field]
        if (
            units[field] != unit
            or type(number) not in (int, float)
            or not low <= number <= high
        ):
            raise ValueError("Invalid weather value")
        return float(number)

    return {
        "at": row["time"],
        "temperature": value("temperature_2m", "°C", -100, 70),
        "feels": value("apparent_temperature", "°C", -150, 150),
        "humidity": value("relative_humidity_2m", "%", 0, 100),
        "code": row["weather_code"],
        "wind": value("wind_speed_10m", "km/h", 0, 600),
        "direction": value("wind_direction_10m", "°", 0, 360),
        "day": bool(row["is_day"]),
    }


def _fetch(path):
    connection = http.client.HTTPSConnection("api.open-meteo.com", timeout=4)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("Weather unavailable")
        body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ValueError("Weather response too large")
        return _current(json.loads(body))
    finally:
        connection.close()


class Weather:
    def __init__(self, latitude, longitude):
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError("Invalid weather coordinates")
        self.path = (
            f"/v1/forecast?latitude={latitude:.1f}&longitude={longitude:.1f}"
            f"&current={FIELDS}&timeformat=unixtime"
        )
        self._lock = threading.Lock()
        self._next = 0
        self._last = None

    def get(self):
        # Only one request refreshes the cache. Other tabs can still read it.
        if self._lock.acquire(blocking=False):
            try:
                if time.monotonic() >= self._next:
                    self._last = _fetch(self.path)
                    self._next = time.monotonic() + 900
            except (
                OSError,
                http.client.HTTPException,
                KeyError,
                ValueError,
                TypeError,
                RecursionError,
            ):
                self._next = time.monotonic() + 300
            finally:
                self._lock.release()
        reading = self._last
        now = time.time()
        if reading and now - MAX_AGE < reading["at"] <= now:
            return reading.copy()
        return None
