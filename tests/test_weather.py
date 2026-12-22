"""Local fixtures only. Never contact a weather service from the test suite."""

import json
import unittest
from unittest.mock import patch

from backyard import weather

NOW = 1800000000
SAMPLE = {
    "time": NOW,
    "temperature_2m": 19,
    "apparent_temperature": 18.8,
    "relative_humidity_2m": 61,
    "weather_code": 2,
    "wind_speed_10m": 15.2,
    "wind_direction_10m": 265,
    "is_day": 0,
}
UNITS = {
    "time": "unixtime",
    "temperature_2m": "°C",
    "apparent_temperature": "°C",
    "relative_humidity_2m": "%",
    "wind_speed_10m": "km/h",
    "wind_direction_10m": "°",
}


def body(current=SAMPLE, units=UNITS):
    return json.dumps(
        {"current": current, "current_units": units, "extra": "omit"}
    ).encode()


class WeatherTests(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(weather, "time"))
        self.advance(0)
        self.https = self.enterContext(
            patch.object(weather.http.client, "HTTPSConnection")
        )
        self.connection = self.https.return_value
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = body()
        self.provider = weather.Weather(40.12345, -74.96987)

    def advance(self, seconds):
        self.clock.time.return_value = NOW + seconds
        self.clock.monotonic.return_value = seconds

    def test_private_coordinates_and_response_fields(self):
        self.https.assert_not_called()
        data = self.provider.get()
        self.https.assert_called_once_with("api.open-meteo.com", timeout=4)
        self.connection.request.assert_called_once_with(
            "GET",
            f"/v1/forecast?latitude=40.1&longitude=-75.0&current={weather.FIELDS}&timeformat=unixtime",
        )
        self.response.read.assert_called_once_with(weather.MAX_BYTES + 1)
        self.connection.close.assert_called_once()
        self.assertEqual(
            data,
            {
                "at": NOW,
                "temperature": 19.0,
                "feels": 18.8,
                "humidity": 61,
                "code": 2,
                "wind": 15.2,
                "direction": 265,
                "day": False,
            },
        )
        self.assertIs(data["day"], False)
        for args in [(90.1, 90), (0, -181), (float("nan"), 0)]:
            with self.assertRaises(ValueError):
                weather.Weather(*args)

    def test_cache_refresh_backoff_recovery_and_expiry(self):
        initial = self.provider.get()
        self.advance(899)
        self.assertEqual(self.provider.get(), initial)
        self.assertEqual(self.https.call_count, 1)
        self.advance(900)
        self.connection.request.side_effect = TimeoutError()
        self.assertEqual(self.provider.get(), initial)
        self.connection.request.side_effect = None
        self.response.read.return_value = body(SAMPLE | {"time": NOW + 1200})
        self.advance(1199)
        self.assertEqual(self.provider.get(), initial)
        self.assertEqual(self.https.call_count, 2)
        self.advance(1200)
        self.assertEqual(self.provider.get()["at"], NOW + 1200)
        self.response.status = 503
        self.advance(8399)
        self.assertEqual(self.provider.get()["at"], NOW + 1200)
        self.advance(8400)
        self.assertIsNone(self.provider.get())

    def test_bad_readings_never_reach_the_dashboard(self):
        for override in (
            {"time": NOW + 1},
            {"time": NOW - 7200},
            {"time": True},
            {"relative_humidity_2m": 101},
            {"temperature_2m": float("nan")},
            {"is_day": 2},
            {"wind_direction_10m": -1},
            {"weather_code": None},
            {"apparent_temperature": "18"},
        ):
            with self.subTest(override=override):
                self.response.read.return_value = body(SAMPLE | override)
                self.assertIsNone(weather.Weather(0, 0).get())
        for invalid in (
            b"?",
            b"{}",
            b"null",
            body(units=UNITS | {"wind_speed_10m": "mph"}),
            body().ljust(weather.MAX_BYTES + 1),
        ):
            self.response.read.return_value = invalid
            self.assertIsNone(weather.Weather(0, 0).get())

    def test_redirect_is_not_followed_and_failures_are_throttled(self):
        self.response.status = 302
        self.assertIsNone(self.provider.get())
        self.response.status = 200
        self.advance(299)
        self.assertIsNone(self.provider.get())
        self.connection.request.assert_called_once()
        self.response.read.assert_not_called()
        self.connection.close.assert_called_once()
        self.advance(300)
        self.assertEqual(self.provider.get()["at"], NOW)

    def test_concurrent_reader_returns_cached_data_during_refresh(self):
        previous = self.provider.get()
        self.advance(900)

        def busy(size):
            self.assertEqual(self.provider.get(), previous)
            return body(SAMPLE | {"time": NOW + 900})

        self.response.read.side_effect = busy
        self.assertEqual(self.provider.get()["at"], NOW + 900)
        self.assertEqual(self.https.call_count, 2)
