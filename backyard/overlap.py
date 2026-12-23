"""Find calls in different parts of one window without counting it twice.

Every threshold below is provisional for BirdNET+ V3.0. The values come from one
clean example recording and synthetic noise, not from labeled yard audio. See
docs/birdnet3.md before changing them or describing accuracy.
"""

import math
import time

ANIMALS = {
    "Canis familiaris": "dog",
    "Sciurus carolinensis": "squirrel",
    "Tamiasciurus hudsonicus": "squirrel",
}
SPEECH = 0.2  # a human score above this rejects the whole window
# A clip may leave the station only below this in the window, both halves and the
# windows on each side. It has not been tested on real voices.
CLIP_SPEECH = 0.05
HINT = 0.5  # best local bird in the full window, for the temporary cue
ANIMAL = 0.6  # top label of the full window is a dog or squirrel
REPEAT = 0.7  # needs a second window 3 to 30 seconds later
SINGLE = 0.9  # shows at once
LOCAL = 0.1  # lowest seasonal score, the geo model authors' suggested line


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


def analyze(model, pcm, week_number, overlap=True, deadline=None, human=None):
    """Include a plausible full-window winner for the temporary listening cue.

    With a deadline on the monotonic clock, the extra passes start only if all
    that remain should finish before it, judged by the slowest pass so far.
    A list given as `human` receives the highest human score of each view scored.
    """
    if len(pcm) != 288000:
        raise ValueError("Expected three seconds of mono signed 16-bit 48 kHz PCM")
    np = model.np
    x = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
    best = None
    slowest = 0
    for done, view in enumerate(_views(x, overlap)):
        if deadline is not None:
            began = time.monotonic()
            if done and began + slowest * (3 - done) > deadline:
                break
        scores = model.score(view)
        if human is not None:
            human.append(float(scores[model.human].max()))
        if deadline is not None:
            slowest = max(slowest, time.monotonic() - began)
        if not np.isfinite(scores).all() or (scores[model.human] > SPEECH).any():
            return True, None, {}, None
        if best is None:
            full = best = scores
        else:
            best = np.maximum(best, scores)

    top = int(full.argmax())
    animal = ANIMALS.get(model.labels[top]) if full[top] >= ANIMAL else None
    prior = model.occurrence(week_number)

    def local(i):
        name = model.labels[i]
        return name in model.birds and prior.get(name, 0) >= LOCAL

    hints = [i for i in np.flatnonzero(full >= HINT) if local(i)]
    winner = None
    if hints:
        i = max(hints, key=lambda i: full[i])
        # The third value says whether the bird is the top sound of the window.
        winner = (model.labels[i], float(full[i]), int(i) == top)
    birds = {
        model.labels[i]: float(best[i])
        for i in np.flatnonzero(best >= REPEAT)
        if local(i)
    }
    return False, winner, birds, animal


def halves(model, pcm, deadline, slowest):
    """The highest human score in each half of a window, for a possible clip.

    Each pass starts only if all that remain should finish before the deadline on
    the monotonic clock. `slowest` is the time of the pass before. Without enough
    time the result is empty, so the clip cannot be shared.
    """
    x = model.np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
    views = _views(x, True)
    next(views)
    human = []
    for view in views:
        began = time.monotonic()
        if began + slowest * (2 - len(human)) > deadline:
            return []
        human.append(float(model.score(view)[model.human].max()))
        slowest = max(slowest, time.monotonic() - began)
    return human


def clear(human):
    """Whether every score passes the stricter limit. An invalid score does not."""
    return bool(human) and all(score <= CLIP_SPEECH for score in human)


def eligible_primary(winner, birds):
    """Only the top sound of the full window, at the match floor, can authorize replay."""
    if winner and all(winner[2:]) and winner[1] >= REPEAT and winner[0] in birds:
        return winner[:2]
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
            if not REPEAT <= score <= 1:
                continue
            if self._repeat(self.display, seconds, name) or score >= SINGLE:
                visible.append(name)
        record = False
        if primary:
            name, score = primary
            if REPEAT <= score <= birds.get(name, 0) <= 1:
                record = self._repeat(self.recording, seconds, name)
                if record and name not in visible:
                    visible.append(name)
        return visible, record
