import fcntl
import hashlib
import io
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import numpy as np

from backyard import audio, models, overlap, setup

ROOT = Path(__file__).resolve().parents[1]
LABELS = (
    "ix,birdnet_id,scientific_name,common_name,taxon_group\n"
    "0,BN1,Cardinalis cardinalis,Northern Cardinal,Aves\n"
    "1,BN2,Cistothorus palustris,Eastern Marsh Wren,Aves\n"
    "2,BN3,Homo sapiens,Human,Mammalia\n"
    "3,BN4,Canis familiaris,Domestic Dog,Mammalia\n"
    "4,BN9,Engine,Engine,Anthropogenic\n"
    "5,BN5,Cyanopsitta spixii,Spix's Macaw,Aves\n"
)
# Another order than the audio labels, with a species the audio model lacks,
# one it hears as part of another class, and animals that are not birds.
REGION = (
    "BN4\tCanis familiaris\tDomestic Dog\n"
    "BN7\tCistothorus paludicola\tWestern Marsh Wren\n"
    "BN2\tCistothorus palustris\tEastern Marsh Wren\n"
    "BN8\tPica pica\tEurasian Magpie\n"
    "BN1\tCardinalis cardinalis\tNorthern Cardinal\n"
    "BN3\tHomo sapiens\tHuman\n"
)


class Interpreter:
    """Stands in for LiteRT. The audio model has two outputs, as the real file does."""

    made = []

    def __init__(self, model_path, num_threads):
        self.path, self.threads = model_path, num_threads
        self.audio = model_path.endswith("audio")
        self.shape = [1, 1] if self.audio else [1, 3]
        self.allocated = False
        self.inputs = []
        self.result = None
        Interpreter.made.append(self)

    def get_input_details(self):
        return [{"index": 7, "shape": np.array(self.shape)}]

    def get_output_details(self):
        if self.audio:
            return [
                {"index": 11, "shape": np.array([1, 1280])},
                {"index": 12, "shape": np.array([1, 6])},
            ]
        return [{"index": 13, "shape": np.array([1, 6])}]

    def resize_tensor_input(self, index, shape, strict):
        assert index == 7 and strict
        self.shape = shape

    def allocate_tensors(self):
        self.allocated = True

    def set_tensor(self, index, values):
        assert index == 7 and self.allocated
        assert list(values.shape) == self.shape and values.dtype == np.float32
        self.inputs.append(values.copy())

    def invoke(self):
        pass

    def get_tensor(self, index):
        assert index == (12 if self.audio else 13)
        return np.array([self.result], dtype=np.float32)


class ModelTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        Interpreter.made = []

    def files(self, labels=LABELS, region=REGION):
        content = {
            models.AUDIO: b"audio",
            models.LABELS: labels.encode(),
            models.REGION: b"region",
            models.REGION_LABELS: region.encode(),
        }
        table = {}
        for name, data in content.items():
            table[name] = ("https://example.invalid/", sha(data), len(data))
            (self.root / name).write_bytes(data)
        return table

    def load(self, **changes):
        litert = ModuleType("ai_edge_litert.interpreter")
        litert.Interpreter = Interpreter
        paths = {models.AUDIO: "audio", models.REGION: "region"}

        def verify(name, path=None):
            return self.root / paths.get(name, name)

        (self.root / "audio").touch()
        (self.root / "region").touch()
        with (
            patch.object(models, "FILES", self.files(**changes)),
            patch.object(models, "DATA", self.root),
            patch.object(models, "verify", verify),
            patch.dict(sys.modules, {"ai_edge_litert.interpreter": litert}),
        ):
            return models.Model(40.0, -75.0, threads=3)

    def test_pinned_files_are_the_apache_licensed_release(self):
        self.assertEqual(len(models.FILES), 4)
        for name, (base, digest, size) in models.FILES.items():
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
            self.assertGreater(size, 100_000)
            self.assertIn(
                base,
                (
                    "https://zenodo.org/records/24362980/files/",
                    "https://github.com/birdnet-team/geomodel/releases/download/v4.0/",
                ),
            )
            self.assertRegex(name, r"^BirdNET\+_(V3\.0|Geomodel_V4\.0)_Global_")
        self.assertEqual(len({digest for _, digest, _ in models.FILES.values()}), 4)
        self.assertLess(sum(size for *_, size in models.FILES.values()), 400 * 1024**2)

    def test_default_path_has_no_noncommercial_model(self):
        for path in [*(ROOT / "backyard").glob("*.py"), *(ROOT / "tools").glob("*.py")]:
            text = path.read_text()
            for old in ("V2.4", "V2_4", "Nachtzuster", "MData_Model", "Model_FP16"):
                self.assertNotIn(old, text, path.name)
        notice = (ROOT / "NOTICE").read_text()
        for text in (notice, "weights under CC BY-NC-SA 4.0", "Non-Commercial use"):
            found = re.findall(r"CC BY-NC|non-?commercial", text, re.IGNORECASE)
            self.assertEqual(bool(found), text is not notice, text[:40])

    def test_verify_checks_presence_size_and_digest(self):
        good = self.root / "good"
        good.write_bytes(b"model")
        table = {"m": ("https://example.invalid/", sha(b"model"), 5)}
        with (
            patch.object(models, "FILES", table),
            patch.object(models, "DATA", self.root),
        ):
            self.assertEqual(models.verify("m", good), good)
            with self.assertRaisesRegex(ValueError, "--fetch-models"):
                models.verify("m")
            good.write_bytes(b"modem")
            with self.assertRaisesRegex(ValueError, "content"):
                models.verify("m", good)
            good.write_bytes(b"model+")
            with self.assertRaisesRegex(ValueError, "size"):
                models.verify("m", good)

    def test_fetch_keeps_only_verified_files(self):
        table = {
            "a": ("https://example.invalid/x/", sha(b"first"), 5),
            "b": ("https://example.invalid/y/", sha(b"second"), 6),
        }
        served = {"https://example.invalid/x/a": b"first"}
        asked = []

        def urlopen(url, timeout):
            asked.append(url)
            return io.BytesIO(served[url])

        data = self.root / "models"
        with (
            patch.object(models, "FILES", table),
            patch.object(models, "DATA", data),
            patch.object(models, "urlopen", urlopen),
            patch("sys.stdout", new=io.StringIO()),
        ):
            for body, message in ((b"secont", "content"), (b"second!", "Oversized")):
                served["https://example.invalid/y/b"] = body
                with self.assertRaisesRegex(ValueError, message):
                    models.fetch()
                self.assertEqual(os.listdir(data), ["a"])
            served["https://example.invalid/y/b"] = b"second"
            models.fetch()
            models.fetch()
            self.assertEqual(sorted(os.listdir(data)), ["a", "b"])
            self.assertEqual(asked.count("https://example.invalid/x/a"), 1)

            # A damaged file is replaced, but only by a download that verified.
            (data / "a").write_bytes(b"f1rst")
            served["https://example.invalid/x/a"] = b"wrong"
            with self.assertRaisesRegex(ValueError, "content"):
                models.fetch()
            self.assertEqual((data / "a").read_bytes(), b"f1rst")
            served["https://example.invalid/x/a"] = b"first"
            (data / "b").write_bytes(b"cut")
            models.fetch()
            self.assertEqual((data / "a").read_bytes(), b"first")
            self.assertEqual((data / "b").read_bytes(), b"second")
        self.assertEqual(sorted(os.listdir(data)), ["a", "b"])
        self.assertEqual(data.stat().st_mode & 0o777, 0o700)

    def test_a_download_does_not_wait_long_for_another_program(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            other = os.open(data, os.O_RDONLY)
            self.addCleanup(os.close, other)
            fcntl.flock(other, fcntl.LOCK_EX)
            box = SimpleNamespace(size=1, space=lambda: True, fetch=models.fetch)
            with (
                patch.object(models, "DATA", data),
                patch.object(models, "BUSY", 0.3),
                patch.object(models, "_fetch") as work,
            ):
                download = setup.Download(box)
                download.start()
                end = time.monotonic() + 5
                while download.state()["state"] == "working":
                    self.assertLess(time.monotonic(), end)
                    time.sleep(0.01)
                self.assertEqual(download.state()["problem"], "busy")
                work.assert_not_called()
                fcntl.flock(other, fcntl.LOCK_UN)
                download.start()
                while download.state()["state"] == "working":
                    self.assertLess(time.monotonic(), end)
                    time.sleep(0.01)
                self.assertEqual(download.state()["state"], "ready")
                work.assert_called_once()

    def test_resampling_keeps_pitch_level_and_timing(self):
        t = np.arange(audio.SIDE) / audio.RATE
        for hz in (0, 200, 1000, 6000, 12000, 14000):
            y = models.resample(np, np.cos(2 * np.pi * hz * t).astype("float32"))
            self.assertEqual(len(y), models.SAMPLES)
            expected = np.cos(2 * np.pi * hz * np.arange(len(y)) / models.RATE)
            self.assertLess(np.abs(y - expected)[500:-500].max(), 1e-3, hz)
        for hz in (17000, 20000, 23900):
            # These would otherwise fold back into the range where birds call.
            y = models.resample(np, np.cos(2 * np.pi * hz * t).astype("float32"))
            self.assertLess(np.abs(y)[500:-500].max(), 1e-3, hz)
        click = np.zeros(audio.SIDE, dtype="float32")
        click[72000] = 1
        self.assertEqual(int(np.abs(models.resample(np, click)).argmax()), 48000)
        self.assertFalse(models.resample(np, np.zeros(audio.SIDE, "float32")).any())
        self.assertEqual(models.resample(np, np.zeros(3, "float32")).dtype, np.float32)
        with self.assertRaises(ValueError):
            models.resample(np, np.zeros(audio.SIDE - 1, dtype="float32"))

    def test_audio_is_resampled_and_scores_are_passed_through(self):
        model = self.load()
        sound, region = Interpreter.made
        self.assertEqual((sound.threads, region.threads), (3, 1))
        self.assertEqual(sound.shape, [1, models.SAMPLES])
        self.assertEqual(
            model.labels[:2], ["Cardinalis cardinalis", "Cistothorus palustris"]
        )
        self.assertEqual(
            model.birds,
            {"Cardinalis cardinalis", "Cistothorus palustris", "Cyanopsitta spixii"},
        )
        self.assertEqual(model.human, [2])
        sound.result = [0.9, 0.1, 0.3, 0, 0, 0]
        tone = np.sin(2 * np.pi * 3000 * np.arange(audio.SIDE) / audio.RATE)
        scores = model.score(tone.astype("float32"))
        np.testing.assert_allclose(scores, sound.result, rtol=1e-6)
        (heard,) = sound.inputs
        spectrum = np.abs(np.fft.rfft(heard[0]))
        self.assertEqual(int(spectrum.argmax()), 3000 * 3)

        # The real rule code reads these scores without another sigmoid.
        pcm = (tone * 8000).astype("<i2").tobytes()
        region.result = [0.9, 0.9, 0.9, 0.9, 0.9, 0.9]
        result = overlap.analyze(model, pcm, 20, False)
        self.assertEqual(result[0], True)  # human score above the speech line
        sound.result = [0.9, 0.1, 0.2, 0, 0, 0]
        speech, winner, birds, animal = overlap.analyze(model, pcm, 20, False)
        self.assertEqual((speech, animal), (False, None))
        self.assertEqual(winner[0], "Cardinalis cardinalis")
        self.assertEqual(list(birds), ["Cardinalis cardinalis"])
        sound.result = [0.1, 0.1, 0.1, 0.8, 0, 0]
        self.assertEqual(
            overlap.analyze(model, pcm, 20, False), (False, None, {}, "dog")
        )

    def test_region_scores_join_by_id_and_cover_split_species(self):
        model = self.load()
        region = Interpreter.made[1]
        # dog, western wren, eastern wren, magpie, cardinal, human
        region.result = [0.9, 0.6, 0.05, 0.8, 0.25, 0.9]
        prior = model.occurrence(20)
        self.assertEqual(set(prior), {"Cardinalis cardinalis", "Cistothorus palustris"})
        self.assertAlmostEqual(prior["Cardinalis cardinalis"], 0.25)
        self.assertAlmostEqual(prior["Cistothorus palustris"], 0.6)
        np.testing.assert_allclose(region.inputs[0], [[40.0, -75.0, 20.0]])
        region.result = [0, 0, 0.3, 0, 0, 0]
        self.assertIs(model.occurrence(20), prior)  # one model run per week
        self.assertEqual(
            model.occurrence(21), {"Cistothorus palustris": 0.30000001192092896}
        )
        for week in (0, 49):
            with self.assertRaises(ValueError):
                model.occurrence(week)

    def test_unexpected_label_files_stop_the_station(self):
        for labels in (
            LABELS.replace("\n1,BN2", "\n2,BN2"),
            LABELS.replace("Cistothorus palustris,", "Cardinalis cardinalis,"),
            LABELS.replace("5,BN5,Cyanopsitta spixii,Spix's Macaw,Aves\n", ""),
            LABELS.replace("Homo sapiens", "Human vocal"),
        ):
            with self.subTest(labels=labels), self.assertRaises(ValueError):
                self.load(labels=labels)
        with self.assertRaises(ValueError):
            self.load(region=REGION + "BN6\tTurdus migratorius\tAmerican Robin\n")


def sha(data):
    return hashlib.sha256(data).hexdigest()


if __name__ == "__main__":
    unittest.main()
