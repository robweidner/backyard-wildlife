"""Find calls in different parts of one window without counting it twice."""

import math

ANIMALS = {
    "Dog": "dog",
    "Sciurus carolinensis": "squirrel",
    "Tamiasciurus hudsonicus": "squirrel",
}


def _bird(label):
    return " " in label and not label.startswith("Human ") and label not in ANIMALS


def _views(x, overlap):
    yield x
    if overlap:
        # Keep time, gain and sample rate intact. Quieter calls can stand out
        # if a louder caller pauses during one half of the three seconds.
        middle = len(x) // 2
        left = x.copy()
        left[middle:] = 0
        yield left
        right = x.copy()
        right[:middle] = 0
        yield right


def analyze(model, pcm, week_number, overlap=True):
    """Include a plausible full-window winner for the temporary listening cue."""
    if len(pcm) != 288000:
        raise ValueError("Expected three seconds of mono signed 16-bit 48 kHz PCM")
    np = model.np
    x = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
    human = [i for i, name in enumerate(model.labels) if name.startswith("Human ")]
    best = None
    for view in _views(x, overlap):
        logits = model.infer(model.audio, view)
        scores = 1 / (1 + np.exp(-np.clip(logits, -70, 70)))
        if not np.isfinite(scores).all() or (scores[human] > 0.2).any():
            return True, None, {}, None
        if best is None:
            index = int(scores.argmax())
            label = model.labels[index]
            score = float(scores[index])
            best = scores
        else:
            best = np.maximum(best, scores)

    animal = ANIMALS.get(label) if score >= 0.60 else None
    prior = model.occurrence(week_number)
    winner = None
    if score >= 0.5 and _bird(label) and prior.get(label, 0) >= 0.03:
        winner = (label, score)
    birds = {}
    for i in np.flatnonzero(best >= 0.8) if overlap else [index]:
        name = model.labels[i]
        value = float(best[i])
        if value >= 0.8 and _bird(name) and prior.get(name, 0) >= 0.03:
            birds[name] = value
    return False, winner, birds, animal


def eligible_primary(winner, birds):
    """Only full-window scores meeting the match floor can authorize replay."""
    if winner and winner[1] >= 0.8 and winner[0] in birds:
        return winner
    return None


def scan(model, pcm, week_number, overlap=True):
    """Return speech veto, eligible full-window winner, best bird scores and animal."""
    speech, winner, birds, animal = analyze(model, pcm, week_number, overlap)
    return speech, eligible_primary(winner, birds), birds, animal


class Matches:
    """Track display and recording eligibility separately within one session."""

    def __init__(self):
        self.display = {}
        self.recording = {}
        self.last = None

    @staticmethod
    def _repeat(pending, seconds, name):
        previous = pending.get(name)
        if previous is None or seconds - previous > 30:
            pending[name] = seconds
        elif seconds - previous >= 3:
            del pending[name]
            return True
        return False

    def observe(self, seconds, primary, birds):
        """Consume one distinct window. Supply its start time in seconds."""
        if not math.isfinite(seconds) or (
            self.last is not None and seconds <= self.last
        ):
            return [], False
        self.last = seconds
        visible = []
        for name, score in birds.items():
            if not _bird(name) or not 0.8 <= score <= 1:
                continue
            if self._repeat(self.display, seconds, name) or score >= 0.95:
                visible.append(name)
        record = False
        if primary:
            name, score = primary
            if _bird(name) and 0.8 <= score <= birds.get(name, 0) <= 1:
                record = self._repeat(self.recording, seconds, name)
                if record and name not in visible:
                    visible.append(name)
        return visible, record
