"""Renders app effects and streams frames to every device that is in effect mode."""

from __future__ import annotations

import collections
import logging
import threading
import time

from .albumcolors import AlbumColors
from .appcolor import AppColor
from .audio import AudioAnalyzer, BeatFilter
from .colors import scale_all
from . import follow, pulse, signals
from .effects import EFFECTS, GAME_EFFECTS, HEARING_EFFECTS, PLAIN, SCREEN_EFFECTS
from .showcalm import ShowCalm
from .soft import Softener
from .genre import DiscogsDetector
from .keys import KeyWatcher
from .load import LoadWatcher
from .screen import ScreenSampler
from .show import SLOW_FPS, ShowDirector, colors_source, stage_spans
from .weather import Weather

log = logging.getLogger(__name__)

SHOW_FPS = 50   # the light show's chases need more frames than the other effects
SLOW_SEND = 0.015   # seconds: a light that takes longer than this to take a frame holds up all the others
IDLE_CHECK = 0.25   # seconds: with no light showing a look the engine sleeps this long at most (a change wakes it at once: poke())


def is_gpu(dev) -> bool:
    """A light that is the graphics card: the ASRock card, or an OpenRGB device of type GPU."""
    if dev.kind == "asrock_gpu":
        return True
    return getattr(getattr(getattr(dev, "_dev", None), "type", None), "name", "") == "GPU"


def pulses(st) -> bool:
    """Whether "Pulse with the music" applies: it is on, and the look doesn't already move to the sound
    (the music looks and the light show do; Screen + sound listens to the game's sound)."""
    return st.pulse > 0 and st.effect not in HEARING_EFFECTS


class EffectEngine:
    def __init__(self, manager, fps: int = 30):
        self.manager = manager
        self.fps = fps
        self.screen = ScreenSampler(display=lambda: manager.config["settings"].get("screen_display") or "",
                                    skip_bars=lambda: manager.config["settings"].get("screen_bars", True))
        self.audio = AudioAnalyzer()
        self.beats = BeatFilter()      # (the beats the music looks may flash to: never closer than FLASH_GAP)
        self.keys = KeyWatcher()
        self.load = LoadWatcher()
        self.appcolor = AppColor(lambda: manager.config["settings"])
        self.album = AlbumColors()          # (its media reader runs only while a light shows "Album colors" or the light show uses the cover's colors: albumcolors.py)
        self.weather = Weather(lambda: manager.config["settings"])
        self.show = ShowDirector(DiscogsDetector(self.audio))
        self.show_active = False
        self._album_fed: tuple | None = None      # the cover colors the show was last given (None: it isn't using the cover)
        self._epoch = time.monotonic()
        self._mem: dict[tuple[str, str], dict] = {}
        self._last: dict[str, float] = {}
        self._rest: dict[str, float] = {}     # light -> when it may have its next frame, after a slow one (SLOW_SEND)
        self._live: dict[str, tuple[float, list]] = {}   # id -> (time, last frame), for the stage view
        self._looks: dict[str, tuple[str, list]] = {}    # id -> (look, the frame it drew): before the brightness and the overlays, kept for the lights that follow it (follow.py)
        self._failed: set[tuple[str, str]] = set()      # (light, look) that failed to draw once: logged once
        self.showcalm = ShowCalm(manager)                # "Calmer at night" for the light show (showcalm.py)
        self._soft = Softener()                          # "Soften flashes" (soft.py)
        self._heard: collections.deque[tuple[float, dict]] = collections.deque(maxlen=40)  # for the sync delay
        self._stop = threading.Event()
        self._kick = threading.Event()     # a light may have started a look: stop sleeping (poke())
        self._thread = threading.Thread(target=self._run, args=(self._stop,), name="effects", daemon=True)   # (its own stop event: restart() gives the next thread a new one)
        self._frame_error = ("", float("-inf"))     # the last frame error that was logged, and when (logged again only when it differs, or now and then)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._kick.set()
        self.album.stop()      # (the media reader goes with the app; the frame loop does it again when it ends, in case a frame was in progress)

    def poke(self) -> None:
        """Something changed that may put a light on a look (a new state, a light that started streaming):
        an engine that is asleep because nothing was drawn looks again now, not at the end of its nap."""
        self._kick.set()

    def restart(self) -> None:
        """Run again after stop(): a Windows shutdown that was called off."""
        if self._thread.is_alive() and not self._stop.is_set():
            return
        self._kick.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(2.0)      # (the old thread ends first: two threads would draw every frame twice)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop,), name="effects", daemon=True)
        self._thread.start()

    def live(self, samples: int = 24) -> dict[str, list[str]]:
        """The colors each streaming light shows right now, a few samples along it (for the UI's
        stage view). Lights that aren't running an app effect aren't in it."""
        now = time.monotonic()
        out = {}
        for dev_id, (at, colors) in list(self._live.items()):
            if now - at > 0.6:
                self._live.pop(dev_id, None)
                continue
            n = len(colors)
            if not n:
                continue
            k = min(n, samples)
            picks = [colors[min(n - 1, int((i + 0.5) * n / k))] for i in range(k)]
            out[dev_id] = ["#%02x%02x%02x" % tuple(max(0, min(255, int(v))) for v in c[:3]) for c in picks]
        return out

    def _delayed(self, now: float, heard: dict, sync: float) -> dict:
        """The music analysis as it was `sync` seconds ago, for the music effects: with Bluetooth
        you hear the sound that much later than the PC plays it. (The light show delays its own
        frames: its beat clock keeps running on the live sound.)"""
        if sync <= 0:
            self._heard.clear()
            return heard
        self._heard.append((now, heard))
        while len(self._heard) > 1 and self._heard[1][0] <= now - sync + 0.01:   # (to the nearest frame)
            self._heard.popleft()
        return self._heard[0][1]

    def _run(self, stop: threading.Event | None = None) -> None:
        stop = self._stop if stop is None else stop
        # Paced with time.sleep, which is exact to ~0.1 ms; Event.wait rounds to Windows' 15.6 ms
        # timer ticks, which made frames come unevenly and movement stutter.
        next_at = time.monotonic()
        while not stop.is_set():
            start = time.monotonic()
            self._kick.clear()      # (before the frame: a poke that comes during it still counts)
            drew = True
            try:
                drew = self._frame(start) is not False
            except Exception as e:
                self._log_frame_error(e)
            if not drew:
                # No light shows a look (the usual state: plain colors): nothing to draw thirty times a
                # second. Sleep until something may have changed, and start a fresh schedule then.
                self._kick.wait(IDLE_CHECK)
                next_at = time.monotonic()
                continue
            next_at += 1 / (SHOW_FPS if self.show_active else self.fps)
            now = time.monotonic()
            if next_at < now - 0.1:  # fell far behind (sleep/hibernate): start a fresh schedule
                next_at = now
            time.sleep(max(0.0, next_at - now))
        self.album.release()      # (stopped: a frame that was in progress may have started the media reader again)

    def _log_frame_error(self, exc: Exception) -> None:
        """A frame failed: said once per kind of error, and again every 5 minutes while it keeps happening (a frame is 30 a second)."""
        text = f"{type(exc).__name__}: {exc}"
        now = time.monotonic()
        last, at = self._frame_error
        if text != last or now - at > 300:
            log.exception("effect frame failed")
            self._frame_error = (text, now)

    def _frame(self, now: float) -> bool:
        """Draws one frame. False when no light shows a look (the engine may sleep, see _run)."""
        targets = [(dev, st if st.mode == "effect" else st.patched({"mode": "effect", "effect": PLAIN.id}))
                   for dev, st in self.manager.stream_targets()]    # (a pulsing plain color is drawn as a look of its own)
        show = [st for _, st in targets if st.effect == "music_show"]
        self.show_active = bool(show)
        settings = self.manager.config["settings"]
        source = colors_source(settings)
        show_album = bool(show) and source == "album"      # (the light show in the cover's colors needs the media reader too)
        album = show_album or any(st.effect == "album_colors" for _, st in targets)
        if not show_album:
            self._album_fed = None
        if not album:
            self.album.release()      # (no light shows the look: the media reader goes; this costs nothing when it isn't running)
        if not targets:
            return False
        t = now - self._epoch
        ctx = {"blind": signals.active(self.manager)}      # ("Color-blind friendly signals": the looks that mean something by color ask)
        soft = bool(self.manager.config["settings"].get("soft_flashes"))
        calm = self.showcalm.update(now) if show else 0.0   # (the light show at night, in quiet hours: showcalm.py)
        if not soft and not calm:
            self._soft.forget()
        spans = {}
        screen = any(st.effect in SCREEN_EFFECTS for _, st in targets)
        if screen:
            ctx["screen"] = self.screen.request()
        game = any(st.effect in GAME_EFFECTS for _, st in targets)
        if any(st.effect == "game_cs2" for _, st in targets):
            ctx["game"] = self.manager.games.cs2.snapshot(now)
        if any(st.effect == "game_lol" for _, st in targets):
            ctx["lol"] = self.manager.games.lol.snapshot(now)
        if any(st.effect == "game_dota" for _, st in targets):
            ctx["dota"] = self.manager.games.dota.snapshot(now)
        if any(st.effect == "game_rl" for _, st in targets):
            ctx["rl"] = self.manager.games.rl.snapshot(now)
        if any(st.effect == "game_wt" for _, st in targets):
            ctx["wt"] = self.manager.games.wt.snapshot(now)
        if any(st.effect == "game_racing" for _, st in targets):
            ctx["racing"] = self.manager.games.racing.snapshot(now)
        if any(st.effect == "game_elite" for _, st in targets):
            ctx["elite"] = self.manager.games.elite.snapshot(now)
        if any(st.effect == "breathe" for _, st in targets):
            ctx["breathe"] = self.manager.breathe.snapshot(now)        # (when it began and which pattern: breathe.py)
        if any(st.effect == "countdown" for _, st in targets):
            ctx["newyear"] = self.manager.newyear.snapshot(now)        # (the seconds left to the new year: newyear.py)
        if any(st.effect in ("typing", "key_heat") for _, st in targets):
            ctx["keys"] = self.keys.recent(now)
        if any(st.effect == "pc_load" for _, st in targets):
            ctx["load"] = self.load.request(now)
        if any(st.effect == "app_color" for _, st in targets):
            ctx["appcolor"] = self.appcolor.request(now)     # (looks at the window in front four times a second, only while a light shows the look: appcolor.py)
        if album:
            ctx["album"] = self.album.request(now)           # (starts the media reader if it isn't running and keeps it going: albumcolors.py)
        if any(st.effect == "weather" for _, st in targets):
            ctx["weather"] = self.weather.request(now)       # (asks Open-Meteo at most every 15 minutes, on its own thread: weather.py)
        pulsing = any(pulses(st) for _, st in targets)
        if pulsing or any(st.effect in HEARING_EFFECTS for _, st in targets):
            heard = self.audio.request()  # one snapshot per frame keeps every light on the same beat
            sync = self.manager.show_sync()["ms"] / 1000
            ctx["audio"] = self._delayed(now, self.beats.apply(heard, now), sync)     # (the show, below, takes the raw beats: it has its own rule)
            if show:  # one show for the whole room; its intensity is the speed of the lights running it
                settings = self.manager.config["settings"]
                intensity = ShowCalm.intensity(sum(st.speed for st in show) / len(show) / 100, calm)
                strobe = settings.get("show_strobe", True) and not soft and not calm    # (softened flashes, or a calm night: no strobes either)
                if show_album:      # (the cover's colors, handed over once for each cover; before any cover none, so the music picks)
                    cover = tuple(self.album.show_colors())
                    if cover != self._album_fed:
                        self._album_fed = cover
                        self.show.set_colors(list(cover))
                else:
                    self.show.set_colors(settings.get("show_colors") if source == "mine" else None)   # (your own colors, or none: the music picks)
                ctx["show"] = self.show.update(heard, now, intensity, strobe, sync)
        flow = bool(self.manager.config["settings"].get("flow")) and any(
            getattr(EFFECTS.get(st.effect), "flows", False) for _, st in targets)
        ctx["flow"] = flow
        followers = any(st.effect == follow.EFFECT for _, st in targets)
        states = dict(self.manager.states) if followers else {}      # (who follows whom: a copy, the manager changes them from other threads)
        drawn: dict[str, tuple[str, list]] = {}      # the looks drawn in this pass: kept at its end, so a follower always reads the pass before (one frame behind, whatever the order of the lights)
        if show or screen or game or flow:   # where each light sits on the stage
            spans = stage_spans(list(self.manager.devices.values()), self.manager.config.data.get("show_layout"))
        for dev, st in targets:
            due = now - self._last.get(dev.id, 0.0) >= 1 / dev.max_fps - 0.004 and now >= self._rest.get(dev.id, 0.0)
            # Slow lights in the show are drawn every frame (only sent when due), so that their
            # hold catches the flashes that fall between two of their updates.
            slow = st.effect == "music_show" and dev.max_fps <= SLOW_FPS
            if not due and not slow:
                continue
            ctx["span"] = spans.get(dev.id, (0.0, 1.0, "front"))
            ctx["fixture"] = getattr(dev, "fixture", None)
            ctx["gpu"] = is_gpu(dev)
            ctx["slow"] = slow
            ctx["fps"] = dev.max_fps    # for looks that hold a flash longer on slow lights (Thunderstorm)
            ctx["followed"] = self._followed(dev, st, states) if st.effect == follow.EFFECT else None
            effect = PLAIN if st.effect == PLAIN.id else EFFECTS.get(st.effect) or EFFECTS["rainbow"]
            try:
                colors = effect.render(t, dev.pixel_count, st, self._mem.setdefault((dev.id, effect.id), {}), ctx)
                if pulses(st):
                    # Gently with the beat: a light that updates about ten times a second (Hue and the like)
                    # can't follow each beat, so it gets a shallower, slower swell (pulse.py).
                    f = pulse.level(self._mem.setdefault((dev.id, "pulse"), {}), now, ctx.get("audio") or {},
                                    st.pulse, soft, dev.max_fps <= SLOW_FPS)
                    colors = scale_all(colors, f)
                drawn[dev.id] = (effect.id, colors)      # (the look as it is: the light's own brightness, the overlays and Soften flashes come after)
                brightness = st.brightness if dev.cap is None else min(st.brightness, dev.cap)   # (the night limit)
                if not dev.hardware_brightness and brightness < 100:
                    colors = scale_all(colors, brightness / 100)
                paint = self.manager.overlay(dev, brightness)    # (Caps Lock and the like, the muted microphone, on a per-key keyboard: lockkeys.py, micmute.py)
                if paint:
                    colors = list(colors)
                    for i, lit in paint.items():
                        if i < len(colors):
                            colors[i] = lit
                if soft or (calm and (st.effect == "music_show" or (followers and self._follows_show(st, states)))):    # (a calm night softens the show's lights, and the lights that show what they show)
                    colors = self._soft.apply(dev.id, colors, now)
            except Exception:
                # (one look that fails on one light: that light skips this frame, the others are drawn.
                # Logged once per light and look, not thirty times a second.)
                if (dev.id, effect.id) not in self._failed:
                    self._failed.add((dev.id, effect.id))
                    log.exception("Drawing %s on %s failed", effect.id, dev.name)
                continue
            self._live[dev.id] = (now, colors)
            if not due:
                continue
            # Never stall the whole frame on a device that is busy with a slow HTTP call.
            if not dev.lock.acquire(blocking=False):
                continue
            try:
                if dev.streaming and dev.online:
                    sent = time.monotonic()
                    dev.send_frame(dev.balanced_frame(colors))   # (_live above keeps the look, not the correction)
                    self._last[dev.id] = now
                    took = time.monotonic() - sent
                    # A light that keeps the frame waiting (a USB or TCP light that is slow to take it) rests
                    # three times as long before its next one: it gets fewer frames, the others none late.
                    if took > SLOW_SEND:
                        self._rest[dev.id] = now + 3 * took
                    else:
                        self._rest.pop(dev.id, None)
            except Exception as e:
                self.manager.report_error(dev, e)
            finally:
                dev.lock.release()
        self._looks.update(drawn)
        for gone in [i for i in self._looks if i not in self.manager.devices]:      # (a light that was removed)
            del self._looks[gone]

    @staticmethod
    def _follows_show(st, states: dict) -> bool:
        """Whether this light shows what a light show light shows, straight or through other lights that follow:
        at night it is softened like the show's own lights, or it would flash with every beat while they swell."""
        seen: set[str] = set()
        while st.mode == "effect" and st.effect == follow.EFFECT and st.follow and st.follow not in seen:
            seen.add(st.follow)
            st = states.get(st.follow)
            if st is None:
                return False
            if st.mode == "effect" and st.effect == "music_show":
                return True
        return False

    def _followed(self, dev, st, states: dict) -> list | None:
        """The colors the light `dev` (running "Same as another light") takes this frame: those of the light it
        follows, from the last pass. None when there is nothing to follow: no light chosen, the light is gone, or
        the two follow each other (round and round, directly or through other lights)."""
        src_id = st.follow
        src, src_state = self.manager.devices.get(src_id), states.get(src_id)
        if not src_id or src is None or src_state is None or follow.closes_cycle(states, dev.id, src_id):
            return None
        paused = bool(getattr(src, "plain_only", False)) and src_state.moves      # (on battery a moving look shows as its plain color)
        return follow.look_of(src_state, self._looks.get(src_id), paused)
