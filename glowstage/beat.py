"""The beat of the music: its tempo and where the beats fall, followed through a whole song.

The light show's clock runs on this. It listens to two things, a frame every 5 ms: how hard the kick
drum's band (30-160 Hz) comes in, and how hard the snare's and the clap's (0.8-5.5 kHz).

- Tempo: what repeats in the last 16 seconds, added up over the song so far, so one odd bar can't
  change it. A song keeps its tempo: another one only wins after it has clearly been ahead for four
  seconds (in a song's first seconds, while nothing is sure yet, sooner).
- The exact tempo: the period that folds the last 30 seconds sharpest, to a fraction of a
  millisecond a beat, so the clock stays on the beat through a break of a minute.
- Where the beat is: kick and snare each say where they fall in the beat, over the song's whole
  groove so far. That long memory is what keeps the lights off the offbeat: in a lot of dance music
  the offbeat hi-hat is as loud as the kick, and the last few seconds alone can't tell them apart.
- In a break (the kick drum is gone) nothing moves: the grid comes out of it as it went in, and the
  count to the drop runs on it.
- Another song: after three seconds of silence everything starts over, and so does the count of
  songs when a tempo it was sure of gives way to an unrelated one (music that runs on without a
  pause). The genre AI judges a song's style afresh on that.

BeatCore does that on the two curves; BeatTracker makes the curves from the sound and keeps the
link between the sound's own clock (samples) and the PC's, so a block that arrives late doesn't
move a beat.
"""

from __future__ import annotations

import collections
import math

import numpy as np

RATE = 48000
HOP = 256                     # a frame every 5.3 ms
SIZE = 1024
FR = RATE / HOP               # 187.5 frames a second
KEEP = int(30 * FR)           # the curves are kept for 30 s
BPM_LO, BPM_HI = 62.0, 190.0
P_MIN, P_MAX = FR * 60 / BPM_HI, FR * 60 / BPM_LO      # frames a beat
NPH = 96                      # places in the beat the folds look at
CRACK = 0.6                   # how much a snare or clap counts next to the kick
CRACK_LEAD = 2                # frames a crack is heard before the thump of a kick played with it (~10 ms)
ENOUGH = 0.06                 # a band says something about the beat's place from about two clear hits on
LONG = 40.0                   # seconds the memory of where the beats fall fades over
SILENCE = 3.0                 # seconds of silence after which whatever comes next is another song
LATE = 0.014                  # seconds a beat is given later than the curves put it (see BeatTracker.read)
FLOOR = 0.25                  # the least a band's level is, as a part of its usual hit (see _level)

_SM = np.exp(-0.5 * (np.arange(-6, 7) / 1.5) ** 2)
_SM /= _SM.sum()
_CS = np.exp(-0.5 * (np.arange(-3, 4) / 1.0) ** 2)
_CS /= _CS.sum()
# (smoothing a fold around the circle, as one matrix: it runs a few hundred times a second)
_CIRC = sum(np.roll(np.eye(NPH), int(i), axis=0) * w for i, w in zip(range(-3, 4), _CS))


def _prior(bpm):
    """How likely a tempo is before anything is heard: most music is around 118, little under 70 or over 180
    (that decides between a tempo and its double or half)."""
    return np.exp(-0.5 * (np.log2(bpm / 118.0) / 0.75) ** 2)


def _related(a: float, b: float) -> bool:
    """Two tempos that are one song: nearly the same (the grid slipped a little), or the same counted another
    way (double, half, in threes). Not a change of song."""
    return abs(a / b - 1) < 0.05 or any(abs(a / b / r - 1) < 0.03 for r in (2.0, 0.5, 1.5, 2 / 3, 4 / 3, 0.75))


def _level(band: np.ndarray, block: int) -> float:
    """How big a band's hits are in a stretch of its curve: where its top 2% begins. And never less than a
    part of the hit that comes in most stretches of `block` frames: a kick every beat is a few frames in a
    hundred and a snare every other beat half that, so in slow or sparse music the top 2% can begin in the
    noise between the hits, and then the noise would be read as the beat."""
    top = float(np.percentile(band, 98))
    k = len(band) // block
    if k < 1:
        return top
    usual = float(np.percentile(band[len(band) - k * block:].reshape(k, block).max(axis=1), 75))
    return max(top, FLOOR * usual)


def _circ(h: np.ndarray) -> np.ndarray:
    """A fold, smoothed around the circle."""
    return _CIRC @ h


def _peak(h: np.ndarray, around: float | None = None, within: float = 0.5) -> tuple[float, float]:
    """The peak of a fold, as a place -0.5..0.5 of a beat from the grid (0 = on it), and its height.
    `around`/`within`: only look that near a place."""
    n = len(h)
    pos = (np.arange(n) + 0.5) / n
    pos = np.where(pos > 0.5, pos - 1, pos)
    if around is not None:
        d = np.abs(pos - around)
        d = np.minimum(d, 1 - d)
        hh = np.where(d <= within, h, -1.0)
    else:
        hh = h
    b = int(np.argmax(hh))
    a, c = h[(b - 1) % n], h[(b + 1) % n]
    den = a - 2 * h[b] + c
    shift = float(np.clip(0.5 * (a - c) / den, -0.5, 0.5)) if den < 0 else 0.0
    p = (b + 0.5 + shift) / n
    return (p - 1 if p > 0.5 else p), float(h[b])


class BeatCore:
    """Tempo and beat grid from the kick curve and the crack curve, a frame at a time (see the module's text).

    After push(): `period` (frames a beat, None while no tempo is known), `theta` (the frame a beat of the grid
    falls on: the one nearest to now), `trust` (0..1: how sure the grid is) and `songs` (goes up when another
    song starts: after a silence, or when a tempo it was sure of gives way to an unrelated one)."""

    def __init__(self):
        self.low = np.zeros(2 * KEEP, dtype=np.float32)     # (each value twice: any window is one slice)
        self.crack = np.zeros(2 * KEEP, dtype=np.float32)
        self.n = 0                       # frames so far
        self.i = 0
        self.jumps = 0                   # (for the benchmarks: how often the grid was moved to another place)
        self.tempo_switches = 0
        self.songs = 0
        self.reset_song()

    def reset_song(self) -> None:
        self.songs += 1
        self.start = self.n              # the first frame of this song (nothing before it is looked at)
        self.period: float | None = None
        self.theta = 0.0
        self.acc: np.ndarray | None = None          # tempo evidence gathered over the song, per lag
        self.cand: tuple[int, int] | None = None    # (lag, since frame) a tempo that is beating the current one
        self.scale = [1e-6, 1e-6]        # the song's usual size of a kick and of a crack
        self.top = [1e-6, 1e-6]          # ... and the most that was, fading over minutes
        self.kick = 0.0                  # how much of a kick drum there is right now, against the song's own
        self.contrast = 0.0              # how clearly the last seconds' beats stand out on the grid
        self.trust = 0.0
        self.since = self.n              # the frame the grid last changed tempo or was moved
        self.silent_run = 0
        self.off: tuple[float, int] | None = None   # (where, since frame) the beats have been falling off the grid
        self.long = np.zeros((2, NPH))   # where in the beat kick and snare have fallen over the song's groove
        self.mass = 0.0                  # ... and how many seconds of groove that is

    # ---- feeding ---------------------------------------------------------------------------------

    def push(self, low: float, crack: float, silent: bool) -> None:
        i = self.i
        self.low[i] = self.low[i + KEEP] = low
        self.crack[i] = self.crack[i + KEEP] = crack
        self.i = (i + 1) % KEEP
        self.n += 1
        self.silent_run = self.silent_run + 1 if silent else 0
        if self.silent_run == int(SILENCE * FR):
            self.reset_song()
        if self.n % 4 == 0:
            if self.n % 92 == 0:                 # (about twice a second)
                self._tempo()
            if self.period:
                self._phase()

    def _window(self, frames: int) -> tuple[np.ndarray, np.ndarray]:
        """The last `frames` frames of this song: (kick, crack), oldest first."""
        m = min(frames, self.n - self.start, KEEP)
        a = self.i + KEEP - m
        return self.low[a:a + m], self.crack[a:a + m]

    def _env(self, frames: int) -> np.ndarray:
        """Kick and crack as one curve, each against its own usual size in this song."""
        low, crack = self._window(frames)
        if len(low) < 16:
            return np.zeros(0)
        return np.convolve(low / self.scale[0] + CRACK * crack / self.scale[1], _SM, "same")

    def _fold(self, e: np.ndarray, period: float, theta: float, tau: float | None = None) -> np.ndarray:
        """Where in the beat a curve's weight falls: NPH places, place 0 on the grid. `e` ends now; `tau`
        (seconds) lets older frames count less."""
        idx = np.arange(self.n - len(e), self.n)
        pos = ((idx - theta) / period) % 1.0
        w = e if tau is None else e * np.exp(-(idx[-1] - idx) / (tau * FR))
        return _circ(np.bincount((pos * NPH).astype(int) % NPH, weights=w, minlength=NPH)[:NPH])

    def _votes(self, frames: int, period: float, theta: float, tau: float) -> np.ndarray:
        """Where the beat is, as the kick drum and the snare each see it over the last seconds, multiplied:
        NPH places, place 0 on the grid. A band that is spread all over the beat (a syncopated 808, claps on
        every eighth) says nothing and leaves the choice to the other; added up, it would drown the other out."""
        low, crack = self._window(frames)
        out = np.ones(NPH)
        if len(low) < 16:
            return out
        for band, scale, lead in ((low, self.scale[0], 0), (crack, self.scale[1], CRACK_LEAD)):
            e = np.convolve(band / scale, _SM, "same")
            if lead:
                e = np.concatenate([np.zeros(lead), e[:-lead]])
            h = _circ(self._fold(e, period, theta, tau))
            mean = float(h.mean())
            out *= 1 + (h - mean) / (mean + ENOUGH)
        return np.maximum(out, 0.0)

    def _sharpest(self, e: np.ndarray, period: float, width: float, steps: int) -> float:
        """The period near `period` (within `width`, as a share) that folds `e` sharpest."""
        cands = period * (1 + np.linspace(-width, width, steps))
        sharp = []
        for c in cands:
            h = self._fold(e, c, float(self.n))
            sharp.append(float(h.max() / max(h.mean(), 1e-9)))
        k = int(np.argmax(sharp))
        x = float(k)
        if 0 < k < steps - 1:
            a, b, c = sharp[k - 1], sharp[k], sharp[k + 1]
            den = a - 2 * b + c
            x = k + (float(np.clip(0.5 * (a - c) / den, -0.5, 0.5)) if den < 0 else 0.0)
        return float(np.interp(x, np.arange(steps), cands))

    # ---- tempo -----------------------------------------------------------------------------------

    def _tempo(self) -> None:
        low, crack = self._window(int(16 * FR))
        m = len(low)
        if m < int(2.5 * FR):
            return
        # The song's usual kick and crack: what the top of the last seconds reaches, and never much less than
        # the song has had (in a break the bass is gone: what is left of it mustn't be blown up into a beat).
        for k, band in enumerate((low, crack)):
            now = _level(band, int(FR))
            self.top[k] = max(now, self.top[k] * 0.998)
            self.scale[k] = max(now, 0.5 * self.top[k], 1e-6)
        self.kick = _level(low[-int(2 * FR):], int(FR / 2)) / self.scale[0]
        if self.kick < 0.5 and self.trust >= 0.3:
            # A break: the kick drum is gone and the grid was sure. Nothing in a break may move it (not the
            # tempo, not the place of the beat): the count to the drop runs on it.
            return
        e = self._env(int(16 * FR))
        x = e - e.mean()
        if not np.any(x):
            return
        nfft = 1 << int(math.ceil(math.log2(2 * m)))
        ac = np.fft.irfft(np.abs(np.fft.rfft(x, nfft)) ** 2)[:m]
        if not ac[0] > 0:
            return
        ac = ac / ac[0] / np.maximum(1e-3, 1 - np.arange(m) / m)        # (as many pairs at every lag)
        lo, hi = math.ceil(P_MIN), int(P_MAX) + 1
        lags = np.arange(lo, hi)

        def at(k):
            return np.where(k < m // 2, ac[np.minimum(k, m - 1)], 0.0)

        # A beat's period also repeats at two and four periods: those count along, so a tempo wins over its
        # double. Squared: a clear beat outweighs a vague intro.
        score = at(lags) + 0.5 * at(2 * lags) + 0.25 * at(4 * lags)
        score = np.maximum(score, 0) ** 2 * _prior(60 * FR / lags)
        if self.acc is None:
            self.acc = np.zeros(len(lags))
        self.acc = self.acc * math.exp(-0.5 / 20.0) + score
        best = int(lags[int(np.argmax(self.acc))])
        if self.period is None:
            self._adopt(best, e)
            return
        if abs(best / self.period - 1) < 0.025:
            self.cand = None
            self._refine()
            return
        # Another tempo is ahead. While this one hasn't proven itself (a song's first seconds, an intro without
        # drums) the other only has to stay ahead for a moment. Once it has (the grid is sure, or seconds of
        # groove have gone by on it), the other has to be clearly ahead, for four seconds: songs hardly ever
        # change tempo.
        cur = min(max(int(round(self.period)), lo), hi - 1)
        sure = self.trust >= 0.5 or self.mass >= 8.0
        if sure and abs(best / (2 * self.period) - 1) < 0.03:
            # Half the tempo it is sure of: the groove thinned out (a kick on the one only, a drum pattern
            # two beats long), the song didn't slow down. The beat stays where it is.
            self.cand = None
            self._refine()
            return
        if sure and float(self.acc[best - lo]) < 1.15 * float(self.acc[cur - lo]):
            self.cand = None
            return
        if self.cand is None or abs(self.cand[0] - best) > 2:
            self.cand = (best, self.n)
        elif self.n - self.cand[1] >= (4.0 if sure else 1.5) * FR:
            if sure and not _related(best, self.period):
                self.songs += 1          # (music that runs on without a pause, at another tempo: the next song)
            self._adopt(best, e)

    def _adopt(self, lag: int, e: np.ndarray) -> None:
        """Take this tempo: its exact period (the one that folds the last seconds sharpest) and where its beats
        fall, as kick and snare see it."""
        self.tempo_switches += self.period is not None
        self.period = min(max(self._sharpest(e, float(lag), 0.015, 61), P_MIN), P_MAX)
        p, _ = _peak(self._votes(int(16 * FR), self.period, float(self.n), 8.0))
        self.theta = self.n + p * self.period
        self.cand = self.off = None
        self.long[:] = 0.0
        self.mass = 0.0
        self.trust, self.since = 0.0, self.n

    def _refine(self) -> None:
        """The exact period: the one that folds the last seconds sharpest, first roughly over 12 s, then finely
        over all 30 s that are kept. The grid turns about now, so the beats of this moment stay where they are."""
        if self.contrast < 1.6:
            return
        for seconds, width, steps in ((12, 0.012, 25), (30, 0.0015, 13)):
            e = self._env(int(seconds * FR))
            if len(e) < int(6 * FR):
                return
            best = self._sharpest(e, self.period, width, steps)
            self.period = min(max(self.period + 0.5 * (best - self.period), P_MIN), P_MAX)

    # ---- where the beat is ---------------------------------------------------------------------------

    def _phase(self) -> None:
        period = self.period
        self.theta += round((self.n - self.theta) / period) * period      # (the grid's beat nearest to now)
        e = self._env(int(6 * FR))
        if len(e) < int(1.5 * FR):
            return
        fast = self._fold(e, period, self.theta, tau=4.0)
        self.contrast = float(fast.max() / max(fast.mean(), 1e-9))
        # Is there a beat to go by? Not without a kick or snare in the last two beats, and not in a break (see
        # _tempo): then the clock runs on by itself, nearly as sure as it was.
        recent = e[-int(2 * period):]
        if (self.contrast < 1.5 or (float(recent.max()) if len(recent) else 0.0) < 0.25
                or (self.kick < 0.5 and self.trust >= 0.3)):
            self.trust *= math.exp(-(4 / FR) / 30.0)
            return
        if self.kick > 0.5 and self._place():
            return
        # On the right place: follow the beats closely (a third of the way to where the last seconds put them).
        pf, _ = _peak(fast, 0.0, 0.12)
        self.theta += 0.3 * pf * period
        sure = min(1.0, max(0.0, (self.contrast - 1.4) / 1.2)) * min(1.0, (self.n - self.since) / (3.0 * FR))
        self.trust = max(sure, self.trust * math.exp(-(4 / FR) / 30.0))

    def _place(self) -> bool:
        """Is the grid on the song's beat, or beside it (half a beat: on the offbeat; a quarter: on a syncopated
        bass note)? Decided on where kick and snare have fallen over the song's whole groove so far, not over
        the last seconds: a rhythm's preference for its beat is often slight (the offbeat hat is as loud as the
        kick) but it is the same all song, so a long memory tells it apart where a short one keeps hopping.
        Only the groove is remembered (the kick drum plays): a break may put its claps anywhere. The longer the
        memory, the smaller the lead the other place needs. True when the grid was moved."""
        period, m = self.period, 4
        keep = math.exp(-(m / FR) / LONG)
        self.long *= keep
        self.mass = self.mass * keep + m / FR
        idx = np.arange(self.n - m, self.n)
        bins = (((idx - self.theta) / period) % 1.0 * NPH).astype(int) % NPH
        a = self.i + KEEP - m
        np.add.at(self.long[0], bins, self.low[a:a + m] / self.scale[0])
        np.add.at(self.long[1], bins, self.crack[a - CRACK_LEAD:a + m - CRACK_LEAD] / self.scale[1])
        if self.n - self.start < 12 * FR:
            # A song's first seconds: there is no memory yet, the last seconds are all there is.
            v = self._votes(int(16 * FR), period, self.theta, 8.0)
            need, wait = 1.15, 0.5
        elif self.mass < 8.0:
            return False
        else:
            v = np.ones(NPH)
            for h in self.long:
                h = _circ(_circ(h))
                mean = float(h.mean())
                v *= 1 + (h - mean) / (mean + ENOUGH * self.mass * FR / NPH)
            v = np.maximum(v, 0.0)
            need, wait = 1.04 + 0.5 / self.mass, 1.0
        ps, hs = _peak(v)
        _, here = _peak(v, 0.0, 0.06)
        if abs(ps) > 0.1 and hs > need * here:
            if self.off is None or abs(self.off[0] - ps) > 0.08:
                self.off = (ps, self.n)
            elif self.n - self.off[1] >= wait * FR:
                self.theta += ps * period
                self.long = np.roll(self.long, -int(round(ps * NPH)), axis=1)
                self.jumps += 1
                self.trust, self.since, self.off = 0.0, self.n, None
                return True
        else:
            self.off = None
        return False


class BeatTracker:
    """The beat of the sound that is fed in, block by block (mono float32 at RATE).

    read() gives the tempo, how sure it is, and when a beat of the grid falls on the PC's clock. The sound has
    its own clock (its samples); blocks arrive a little late and not evenly (a busy PC, one program's sound in
    bursts). The link between the two is the earliest any block of the last seconds arrived for its place in
    the sound, so a late block doesn't move a beat."""

    def __init__(self):
        self.core = BeatCore()
        self._win = np.hanning(SIZE).astype(np.float32)
        freqs = np.fft.rfftfreq(SIZE, 1 / RATE)
        self._lowb = (freqs >= 30) & (freqs < 160)
        self._crackb = (freqs >= 800) & (freqs < 5500)
        self._tail = np.zeros(0, dtype=np.float32)     # sound not yet in a whole frame
        self._prev: np.ndarray | None = None           # the last frame's spectrum
        self._samples = 0                              # sound fed so far
        self._offs: collections.deque[float] = collections.deque(maxlen=256)   # (arrival - place in the sound), ~5 s
        self._off: float | None = None

    def feed(self, mono: np.ndarray, now: float, quiet: bool = False) -> None:
        """A block of sound that ended at about `now` (the PC's clock). `quiet`: nothing is playing in it."""
        n = len(mono)
        if n == 0:
            return
        self._samples += n
        off = now - self._samples / RATE
        if self._offs and abs(off - self._offs[-1]) > 1.0:
            self._offs.clear()          # (the stream stood still, or the clock was set: start the link over)
        self._offs.append(off)
        self._off = min(self._offs)
        data = np.concatenate([self._tail, np.asarray(mono, dtype=np.float32)])
        k = (len(data) - SIZE) // HOP + 1 if len(data) >= SIZE else 0
        if k <= 0:
            self._tail = data
            return
        frames = data[np.arange(SIZE)[None, :] + HOP * np.arange(k)[:, None]]
        self._tail = data[k * HOP:]
        # How hard each band comes in: how much louder (in log terms) each frequency got since the last frame.
        mag = np.log1p(np.abs(np.fft.rfft(frames * self._win, axis=1)) * 100)
        rise = np.maximum(np.diff(mag, axis=0, prepend=(mag[:1] if self._prev is None else self._prev[None, :])), 0)
        self._prev = mag[-1]
        low, crack = rise[:, self._lowb].sum(axis=1), rise[:, self._crackb].sum(axis=1)
        core = self.core
        for j in range(k):
            core.push(float(low[j]), float(crack[j]), quiet)

    @property
    def songs(self) -> int:
        """Goes up when another song starts (see BeatCore)."""
        return self.core.songs

    def read(self) -> tuple[float, float, float | None]:
        """(beats a minute, how sure 0..1, when a beat of the grid falls on the PC's clock), or (0, 0, None)
        while no beat is known. The beat is given LATE seconds after the middle of the frame its kick comes in:
        the light show's lead was set by ear against the beat finder before this one, which heard a beat that
        much later; keeping that keeps the lights where they were."""
        core = self.core
        if not core.period or self._off is None:
            return 0.0, 0.0, None
        at = (core.theta * HOP + SIZE / 2) / RATE + self._off + LATE
        return 60 * FR / core.period, float(core.trust), at
