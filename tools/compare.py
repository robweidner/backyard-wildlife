"""Compare one pass and three passes per window with local reference recordings.

Run from the project root with python -m tools.compare --help. Install FFmpeg
and fetch the models first. Recordings stay in memory and results are counts.
These are controlled mixes of reused recordings, not estimates of field accuracy.
"""

import argparse
import collections
import itertools
import subprocess
from pathlib import Path

import numpy as np

from backyard.models import Model
from backyard.overlap import LOCAL, Matches, scan

RATE = 48000
FRAME = RATE * 3


def read(path):
    file = Path(path).resolve(strict=True)
    if not file.is_file():
        raise ValueError("Expected a local recording")
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(file),
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-t",
            "19",
            "-f",
            "f32le",
            "-",
        ]
    )
    x = np.frombuffer(raw, dtype="<f4")
    if len(x) != RATE * 19 or not np.isfinite(x).all():
        raise ValueError("Expected at least 19 seconds of usable audio")
    segments = []
    for offset in (0, RATE):
        y = x[offset : offset + 18 * RATE]
        if np.ptp(y) == 0:
            raise ValueError("Recording is silent or constant")
        segments.append(y / np.sqrt(np.mean(y * y)))
    return segments


def mixes(streams):
    for a, b in itertools.permutations(streams, 2):
        for x, y in itertools.product(streams[a], streams[b]):
            for db in (0, -6, -12):
                z = x + y * 10 ** (db / 20)
                peak = np.max(np.abs(z))
                if peak == 0 or not np.isfinite(peak):
                    raise ValueError("Expected two distinct recordings")
                pcm = (z * 0.78 / peak * 32768).round().astype("<i2")
                yield a, b, db, pcm.reshape(-1, FRAME)


def estimate(model, frames, week, overlap):
    matches = Matches()
    found = set()
    for n, frame in enumerate(frames):
        speech, primary, birds, _ = scan(model, frame.tobytes(), week, overlap)
        if not speech:
            visible, _ = matches.observe(3 * n, primary, birds)
            found.update(visible)
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--week", type=int, required=True, help="Model week (1 to 48)")
    parser.add_argument("--latitude", type=float, required=True)
    parser.add_argument("--longitude", type=float, required=True)
    parser.add_argument(
        "files",
        nargs="+",
        metavar="taxon=path",
        help="At least two 19-second local files, e.g. 'Cardinalis cardinalis=cardinal.wav'",
    )
    args = parser.parse_args()
    if not -90 <= args.latitude <= 90 or not -180 <= args.longitude <= 180:
        parser.error("Invalid geographic coordinates")
    model = Model(args.latitude, args.longitude)
    prior = model.occurrence(args.week)
    streams = {}
    for spec in args.files:
        taxon, path = spec.split("=", 1)
        if prior.get(taxon, 0) < LOCAL:
            parser.error("Unknown species or below the regional threshold: " + taxon)
        streams[taxon] = read(path)
    if len(streams) < 2:
        parser.error("At least two distinct eligible species required")
    results = collections.defaultdict(collections.Counter)
    for a, b, db, frames in mixes(streams):
        for overlap in (False, True):
            found = estimate(model, frames, args.week, overlap)
            c = results["overlap" if overlap else "baseline", db]
            c["sequences"] += 1
            c["both"] += int(a in found and b in found)
            c["second"] += int(b in found)
            c["unexpected"] += int(bool(found - {a, b}))
    for (mode, db), counts in results.items():
        print(mode, db, "dB", dict(counts))


if __name__ == "__main__":
    main()
