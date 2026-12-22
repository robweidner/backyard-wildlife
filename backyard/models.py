"""Opt-in download and verification of the BirdNET 2.4 audio and region models."""

import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

DATA = Path.home() / ".local/share/backyard-wildlife/models"
BASE = (
    "https://raw.githubusercontent.com/Nachtzuster/BirdNET-Pi/"
    "88985a3a6fb1931a33f26ba1c46717a2a444c5b7/model/BirdNET_GLOBAL_6K_V2.4_"
)
FILES = {
    "MData_Model_V2_FP16.tflite": "1226f23fc20362617deb09178f366111b70cf085c2c82893f2814e5acedce6c2",
    "Model_FP16.tflite": "5c64ba3ffab264ccbfafe784896392051a86be63b0cc507e7683db7df114546b",
    "Model_FP16_Labels.txt": "3559fbf2d79df985897b4b8e1a6266c1fbb25a95a4c3cecd66c1d090d3dc0b12",
}


def verify(name, path=None):
    path = path or DATA / name
    if not path.is_file():
        raise ValueError("Missing model file. Run python -m backyard --fetch-models")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != FILES[name]:
            raise ValueError(f"Unexpected file content in {path}")
    return path


def fetch():
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in FILES:
        path = DATA / name
        if not path.exists():
            with NamedTemporaryFile(dir=DATA, delete=False) as tmp:
                pending = Path(tmp.name)
                try:
                    with urlopen(BASE + name, timeout=90) as response:
                        while chunk := response.read(256 * 1024):
                            if tmp.tell() + len(chunk) > 100 * 1024**2:
                                raise ValueError("Oversized model")
                            tmp.write(chunk)
                    tmp.flush()
                    verify(name, pending)
                    os.replace(pending, path)
                finally:
                    pending.unlink(missing_ok=True)
        print("Verified", verify(name).name)


class Model:
    def __init__(self, latitude, longitude):
        import numpy as np
        from ai_edge_litert.interpreter import Interpreter

        self.np = np
        self.position = (latitude, longitude)
        self._week = None
        self.labels = verify("Model_FP16_Labels.txt").read_text().splitlines()
        self.audio = Interpreter(
            model_path=str(verify("Model_FP16.tflite")), num_threads=2
        )
        self.region = Interpreter(
            model_path=str(verify("MData_Model_V2_FP16.tflite")), num_threads=1
        )
        for model in (self.audio, self.region):
            model.allocate_tensors()
            if model.get_output_details()[0]["shape"][-1] != len(self.labels):
                raise ValueError("Label mismatch")

    def infer(self, model, samples):
        model.set_tensor(model.get_input_details()[0]["index"], samples.reshape(1, -1))
        model.invoke()
        return model.get_tensor(model.get_output_details()[0]["index"])[0]

    def occurrence(self, number):
        if not 1 <= number <= 48:
            raise ValueError("Week outside the model range")
        if self._week != number:
            x = self.np.array([*self.position, number], dtype="float32")
            self._prior = dict(zip(self.labels, self.infer(self.region, x).tolist()))
            self._week = number
        return self._prior
