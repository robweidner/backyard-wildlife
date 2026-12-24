"""Opt-in download and verification of the BirdNET+ V3.0 audio and geo models.

The audio model takes 32 kHz mono audio. The station captures at 48 kHz, so each
window is resampled here before it is scored. Model outputs are scores from 0 to 1.
"""

import csv
import fcntl
import hashlib
import os
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

DATA = Path.home() / ".local/share/backyard-wildlife/models"
AUDIO = "BirdNET+_V3.0_Global_12K_FP32.tflite"
LABELS = "BirdNET+_V3.0_Global_12K_Labels.csv"
REGION = "BirdNET+_Geomodel_V4.0_Global_17K_FP32.tflite"
REGION_LABELS = "BirdNET+_Geomodel_V4.0_Global_17K_Labels.txt"
ZENODO = "https://zenodo.org/records/24362980/files/"
GEOMODEL = "https://github.com/birdnet-team/geomodel/releases/download/v4.0/"
# Name: source, SHA-256 and exact size in bytes. FP32 files compute the same way
# on every board. The FP16 files can switch to half-precision arithmetic on CPUs
# that support it, which would change scores between a Pi 4 and a Pi 5.
FILES = {
    AUDIO: (
        ZENODO,
        "07cd8e54fe6cd9315025d6703c2c15e6976c22dc17e96ccf8d77776ae241a5e2",
        344136732,
    ),
    LABELS: (
        ZENODO,
        "88d976477fac81127ac8ac4c215c37749d0a6537944112ea606d321317cb7640",
        8007144,
    ),
    REGION: (
        GEOMODEL,
        "4e463d51376bc3272cbf1069a6d99620874f18ee7a6aa9e3b050ad01c1bf24a6",
        37586128,
    ),
    REGION_LABELS: (
        GEOMODEL,
        "d29ac5169565bc26c89ec406bc969937622f0e41500ef9a40b959a1ec5e83615",
        851671,
    ),
}
TOTAL = sum(size for _, _, size in FILES.values())
CAPTURE_RATE = 48000
RATE = 32000
SAMPLES = RATE * 3
# The geo model scores a few populations separately that the audio model hears
# as one class. Each audio class takes the highest score of the species it
# covers. Adapted from birdnet 1.8.0 (MIT), birdnet/acoustic/models/v3_0/splits.py,
# checked there against the two label files pinned above.
SPLIT_FROM = {
    "Bubo nacurutu": "Bubo virginianus",
    "Bubo nigrescens": "Bubo virginianus",
    "Campephilus splendens": "Campephilus haematogaster",
    "Camptostoma caucae": "Camptostoma obsoletum",
    "Camptostoma flaviventre": "Camptostoma obsoletum",
    "Camptostoma napaeum": "Camptostoma obsoletum",
    "Camptostoma pusillum": "Camptostoma obsoletum",
    "Camptostoma sclateri": "Camptostoma obsoletum",
    "Cistothorus paludicola": "Cistothorus palustris",
    "Diglossa melanopis": "Diglossa cyanea",
    "Enicurus frontalis": "Enicurus leschenaulti",
    "Enicurus sinensis": "Enicurus leschenaulti",
    "Erithacus superbus": "Erithacus rubecula",
    "Hierococcyx tiganada": "Hierococcyx bocki",
    "Hypsipetes flavicaudus": "Hypsipetes affinis",
    "Macropygia albicapilla": "Macropygia doreya",
    "Mitrephanes aurantiiventris": "Mitrephanes phaeocercus",
    "Mixornis woodi": "Mixornis gularis",
    "Myophonus flavirostris": "Myophonus caeruleus",
    "Myzomela annabellae": "Myzomela boiei",
    "Oenanthe halophila": "Oenanthe lugens",
    "Patagona peruviana": "Patagona gigas",
    "Ptilorrhoa nigricrissus": "Ptilorrhoa caerulescens",
    "Pycnonotus porphyreus": "Pycnonotus plumosus",
    "Sakesphorus pulchellus": "Sakesphorus canadensis",
    "Syma ochracea": "Syma torotoro",
    "Tanysiptera doris": "Tanysiptera galatea",
    "Tanysiptera margarethae": "Tanysiptera galatea",
    "Tanysiptera nais": "Tanysiptera galatea",
    "Tanysiptera rosseliana": "Tanysiptera galatea",
    "Tringa inornata": "Tringa semipalmata",
    "Turdus phaeopygus": "Turdus albicollis",
    "Xenodacnis petersi": "Xenodacnis parina",
}

BUSY = 30  # seconds to wait for another program's download


def verify(name, path=None):
    path = path or DATA / name
    if not path.is_file():
        raise ValueError("Missing model file. Run python -m backyard --fetch-models")
    _, digest, size = FILES[name]
    if path.stat().st_size != size:
        raise ValueError(f"Unexpected file size for {path}")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError(f"Unexpected file content in {path}")
    return path


@contextmanager
def _alone(limit=None):
    """One download at a time, also between two programs. The next one waits, at
    most this many seconds. Then it ends with BlockingIOError."""
    end = limit and time.monotonic() + limit
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = os.open(DATA, os.O_RDONLY)
    try:
        while end:
            try:
                fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    raise
                time.sleep(0.2)
        else:
            fcntl.flock(folder, fcntl.LOCK_EX)
        yield
    finally:
        os.close(folder)


def fetch(progress=None):
    """Download what is missing and check everything.

    progress(done, checking) receives the bytes that are here so far. Someone is
    watching then, so it does not wait long for another program.
    """
    with _alone(BUSY if progress else None):
        _fetch(progress)


def _fetch(progress):
    for left in DATA.glob("part-*"):  # from a download that lost power
        left.unlink()
    done = 0
    tell = progress or (lambda *_: None)
    for name, (base, _, size) in FILES.items():
        path = DATA / name
        tell(done, path.exists())
        try:
            verify(name)
        except ValueError:
            # Missing or damaged. The copy in place is replaced only by a
            # download that verified.
            with NamedTemporaryFile(dir=DATA, prefix="part-", delete=False) as tmp:
                pending = Path(tmp.name)
                try:
                    with urlopen(base + name, timeout=90) as response:
                        while chunk := response.read(256 * 1024):
                            if tmp.tell() + len(chunk) > size:
                                raise ValueError("Oversized model")
                            tmp.write(chunk)
                            tell(done + tmp.tell(), False)
                    tmp.flush()
                    tell(done + size, True)
                    verify(name, pending)
                    os.replace(pending, path)
                finally:
                    pending.unlink(missing_ok=True)
        done += size
        if progress is None:
            print("Verified", name, flush=True)


def _filters(np):
    """Two phases of one low-pass filter for the 48 kHz to 32 kHz conversion."""
    n = np.arange(-120, 121)
    # Designed at 96 kHz: pass up to about 14 kHz, stop by 17 kHz so nothing
    # audible folds back below 15 kHz.
    h = np.sinc(n * 31000 / 96000) * np.kaiser(241, 8.0)
    h *= 2 / h.sum()
    return h[0::2].astype("float32"), h[1::2].astype("float32")


def resample(np, x, filters=None):
    """Convert float samples from 48 kHz to 32 kHz without changing their timing."""
    if len(x) % 3:
        raise ValueError("Expected a whole number of 48 kHz sample triplets")
    even, odd = filters or _filters(np)
    y = np.empty(len(x) // 3 * 2, dtype="float32")
    y[0::2] = np.convolve(x, even)[60 : 60 + len(x) : 3]
    y[1::2] = np.convolve(x, odd)[61 : 61 + len(x) : 3]
    return y


class Model:
    def __init__(self, latitude, longitude, threads=2):
        import numpy as np
        from ai_edge_litert.interpreter import Interpreter

        self.np = np
        self.position = (latitude, longitude)
        self._week = None
        self._filters = _filters(np)
        with verify(LABELS).open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        if [row["ix"] for row in rows] != [str(i) for i in range(len(rows))]:
            raise ValueError("Label order mismatch")
        self.labels = [row["scientific_name"] for row in rows]
        if len(set(self.labels)) != len(rows):
            raise ValueError("Duplicate label")
        self.birds = {
            row["scientific_name"] for row in rows if row["taxon_group"] == "Aves"
        }
        self.human = [self.labels.index("Homo sapiens")]
        self.audio = Interpreter(model_path=str(verify(AUDIO)), num_threads=threads)
        self.region = Interpreter(model_path=str(verify(REGION)), num_threads=1)
        self.audio.resize_tensor_input(
            self.audio.get_input_details()[0]["index"], [1, SAMPLES], strict=True
        )
        self.audio.allocate_tensors()
        self.region.allocate_tensors()
        self._scores = self._output(self.audio, len(rows))

        # Join the two models by BirdNET ID. The label orders differ.
        ids = {row["birdnet_id"]: row["scientific_name"] for row in rows}
        index = {name: i for i, name in enumerate(self.labels)}
        target = []
        for line in verify(REGION_LABELS).read_text(encoding="utf-8").splitlines():
            key, scientific, _ = line.split("\t")
            name = ids.get(key) or SPLIT_FROM.get(scientific)
            target.append(index[name] if name in self.birds else -1)
        self._occurrence = self._output(self.region, len(target))
        self._target = np.array(target)

    @staticmethod
    def _output(model, size):
        found = [
            d["index"] for d in model.get_output_details() if d["shape"][-1] == size
        ]
        if len(found) != 1:
            raise ValueError("Label mismatch")
        return found[0]

    def _run(self, model, output, values):
        model.set_tensor(model.get_input_details()[0]["index"], values.reshape(1, -1))
        model.invoke()
        return model.get_tensor(output)[0]

    def score(self, samples):
        """Score three seconds of 48 kHz float samples for every label."""
        return self._run(
            self.audio, self._scores, resample(self.np, samples, self._filters)
        )

    def occurrence(self, number):
        """Seasonal scores for local birds by scientific name. Others are absent."""
        if not 1 <= number <= 48:
            raise ValueError("Week outside the model range")
        if self._week != number:
            np = self.np
            x = np.array([*self.position, number], dtype="float32")
            scores = self._run(self.region, self._occurrence, x)
            best = np.zeros(len(self.labels), dtype="float32")
            keep = self._target >= 0
            np.maximum.at(best, self._target[keep], scores[keep])
            self._prior = {
                self.labels[i]: float(best[i]) for i in np.flatnonzero(best > 0)
            }
            self._week = number
        return self._prior
