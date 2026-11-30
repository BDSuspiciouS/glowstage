"""The colors of what's playing, for the "Album colors" look: only while a light shows it.

The lights take the colors of the cover art of whatever the PC is playing: Spotify, a browser playing
YouTube, Apple Music, any program that shows up in Windows' media flyout (the volume pop-up with the
song and its cover). When the song changes the colors glide over to the new cover's over about two
seconds: calm, never a flash.

Where the cover comes from: Windows already keeps the title, the artist and the cover picture of the
current media (its "Global System Media Transport Controls"). A small PowerShell script, started
hidden, asks for them every two seconds, and only when the song changes it saves the cover to one
file in Glowstage's data folder (overwritten each time) and prints one line about it. Nothing is
sent anywhere, and the script reads nothing that the media flyout doesn't show.

The script runs only while some light shows the look: the engine asks for the colors each frame while
one does (`request`), and tells it when none does (`release`) or when the app quits (`stop`). A script
that stops by itself is started again after a pause that grows (5 seconds up to a minute), so a
broken PowerShell never becomes a busy loop.

Which colors: the picture's few main colors (palette.py, the same as "From a picture"), made for
LEDs: a dark cover is lifted to a usable brightness and a grey one becomes a soft warm white.
Nothing playing keeps the last cover's colors. Before any cover is known the lights show a calm,
warm, quiet palette (NEUTRAL_PALETTE).

Everything that touches Windows (the script) is passed in as `reader_factory`, so the tests give
`AlbumColors` a reader of their own and never start PowerShell; the picking and the glide are plain
Python and numpy.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import subprocess
import threading

import numpy as np
from PIL import Image

from . import palette
from .colors import hex_to_rgb
from .paths import DATA_DIR
from .show import led_color

log = logging.getLogger(__name__)

COVER_FILE = DATA_DIR / "album_cover.img"     # the one file the cover is written to (overwritten for each song)
GLIDE = 2.0               # seconds a change of cover takes
SLOTS = 5                 # a palette is always this many colors, so two palettes of different size can glide into each other
MAX_LINE = 4096           # a line from the script longer than this is thrown away (it should be a few hundred bytes)
TEXT_MAX = 120            # a title or an artist is cut to this
RETRY_FIRST, RETRY_MAX = 5.0, 60.0     # seconds before a script that stopped is started again; doubles each time
STABLE = 20.0             # a script that ran this long without stopping starts the pause over

# Before any cover is known: dusk amber, a muted clay rose and soft sand. Warm and quiet on purpose:
# it is what a room shows when nothing has played yet, so it shouldn't look like a verdict on the
# music, nor be a bright color that startles at the moment the look is switched on.
NEUTRAL_PALETTE = ("#c98a4b", "#b0647a", "#e8cfa8")

DARK_BELOW = 128          # a cover whose brightest pixel is under this (out of 255) is lifted as a whole before its colors are taken
LIFT_TO = 220
USABLE = 0.7              # no color of a cover is dimmer than this share of full brightness (see _usable)


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(float(v))))) for v in rgb[:3])


def _lifted(img: Image.Image) -> Image.Image:
    """A very dark cover, brightened as a whole so that its own colors can be taken (palette.main_colors
    ignores near-black). A black one stays black: it has no colors to find."""
    arr = np.asarray(img.convert("RGB"), dtype=np.float32)
    peak = float(arr.max()) if arr.size else 0.0
    if peak <= 0 or peak >= DARK_BELOW:
        return img
    return Image.fromarray(np.clip(arr * (LIFT_TO / peak), 0, 255).astype(np.uint8), "RGB")


def palette_of(img: Image.Image) -> list[str]:
    """The 1 to 5 main colors of a cover, as #rrggbb made for LEDs, from the left of the picture to the
    right. A colorful cover gives its colors; a grey one a soft warm white; a dark one its colors,
    lifted; a black one a dim warm white (palette.py and show.led_color decide what "usable" is)."""
    try:
        got = palette.main_colors(_lifted(img))
    except ValueError:      # (nothing but black: there is no color to take, so the dimmest usable light)
        got = []
    if not got:
        got = [_hex(led_color("#000000") * 255)]
    return [_usable(c) for c in got[:SLOTS]]


def _usable(hexed: str) -> str:
    """A color never dimmer than USABLE of full (palette.py lifts colors to 65 %, and a grey to 60 % of a
    warm white; a cover is the one thing in the room, so it gets a little more). The hue stays."""
    rgb = hex_to_rgb(hexed)
    peak = max(rgb)
    return hexed if peak >= USABLE * 255 else _hex([v * USABLE * 255 / peak for v in rgb])


def read_palette(path) -> list[str]:
    """palette_of for a cover file (any picture Pillow can read; refused, with ValueError, when it can't)."""
    return palette_of(palette.read(str(path)))


def slots(colors) -> list[tuple[float, float, float]]:
    """A palette as exactly SLOTS colors, each of the real ones held for its share of them
    ([a, b, c] becomes a a b b c), so that any two palettes blend into each other slot by slot."""
    rgb = [tuple(float(v) for v in hex_to_rgb(c)) for c in colors] or [tuple(float(v) for v in hex_to_rgb(NEUTRAL_PALETTE[0]))]
    return [rgb[int(k * len(rgb) / SLOTS)] for k in range(SLOTS)]


def neutral_slots() -> list[tuple[int, int, int]]:
    return [tuple(int(round(v)) for v in c) for c in slots(NEUTRAL_PALETTE)]


# ---- what Windows says (never reached by the tests) ---------------------------------------------

# One long-running script. Every two seconds it asks Windows for the current media session; only when
# the title, the artist or the program changed it saves the cover and prints one JSON line:
# {"title", "artist", "app", "cover": path} or {"none": true}. It keeps going after an error (one line
# {"error": ...}) and ends when Glowstage closes its input, or when Glowstage is gone. Its output is
# UTF-8, so a song's title comes through whole.
SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$parentPid = __PARENT__
$cover = __COVER__
$out = New-Object System.IO.StreamWriter([Console]::OpenStandardOutput(), (New-Object System.Text.UTF8Encoding($false)))
$out.AutoFlush = $true
function Say($o) { $out.WriteLine(($o | ConvertTo-Json -Compress)) }
try {
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
  $null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType = WindowsRuntime]
  $null = [Windows.Storage.Streams.IRandomAccessStreamWithContentType, Windows.Storage.Streams, ContentType = WindowsRuntime]
  $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
  function Wait-Op($op, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
    if (-not $task.Wait(8000)) { throw 'Windows did not answer' }
    $task.Result
  }
  $manager = $null
  $buffer = New-Object byte[] 1
  $closed = [Console]::OpenStandardInput().ReadAsync($buffer, 0, 1)      # (done when Glowstage closes its end; the console reader's own ReadLineAsync blocks)
} catch { Say @{ error = "start: $($_.Exception.Message)" }; exit 1 }
$last = $null
$coverTries = 0
$hasCover = $false
$lastError = ''
while ($true) {
  if ($closed.IsCompleted) { break }
  if (-not (Get-Process -Id $parentPid -ErrorAction SilentlyContinue)) { break }
  try {
    if ($null -eq $manager) {
      $manager = Wait-Op ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
    }
    $session = $manager.GetCurrentSession()
    if ($null -eq $session) {
      if ($last -ne 'none') { $last = 'none'; Say @{ none = $true } }
    } else {
      $props = Wait-Op ($session.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
      $key = "$($session.SourceAppUserModelId)|$($props.Title)|$($props.Artist)"
      $fresh = $key -ne $last
      if ($fresh) { $last = $key; $coverTries = 0; $hasCover = $false }
      # (Windows sometimes has the cover a moment after the title: a song without one is asked again a few rounds)
      if ($fresh -or (-not $hasCover -and $coverTries -lt 4)) {
        $has = $false
        if ($null -ne $props.Thumbnail) {
          try {
            $stream = Wait-Op ($props.Thumbnail.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType])
            if ($stream.Size -gt 0 -and $stream.Size -lt 8MB) {
              $source = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($stream)
              $file = [System.IO.File]::Create($cover + '.tmp')
              try { $source.CopyTo($file) } finally { $file.Dispose(); $source.Dispose() }
              Move-Item -LiteralPath ($cover + '.tmp') -Destination $cover -Force
              $has = $true
            }
          } catch { Say @{ error = "cover: $($_.Exception.Message)" } }
        }
        if (-not $has) { $coverTries++ }
        if ($fresh -or $has) {
          $hasCover = $has
          $line = @{ title = [string]$props.Title; artist = [string]$props.Artist; app = [string]$session.SourceAppUserModelId }
          if ($has) { $line.cover = $cover }
          Say $line
        }
      }
    }
    $lastError = ''
  } catch {
    $manager = $null
    $last = $null
    $message = $_.Exception.Message
    if ($message -ne $lastError) { $lastError = $message; Say @{ error = $message } }
  }
  Start-Sleep -Milliseconds 2000
}
"""


def script_text(parent_pid: int, cover_file=COVER_FILE) -> str:
    """The script with this program's process and the cover file put in (as plain PowerShell strings)."""
    from .winutil import _ps
    return SCRIPT.replace("__PARENT__", str(int(parent_pid))).replace("__COVER__", _ps(str(cover_file)))


def read_lines(stream, on_line, limit: int = MAX_LINE) -> None:
    """Every line of the script's output to on_line (text). A line longer than `limit` is thrown away
    unread, so a script gone wrong can't fill the memory; a closed stream ends it."""
    skipping = False
    while True:
        raw = stream.readline(limit + 1)
        if not raw:
            return
        whole = raw.endswith(b"\n")
        if skipping or (not whole and len(raw) > limit):
            skipping = not whole      # (the rest of an over-long line goes too, up to its end)
            continue
        try:
            on_line(raw.decode("utf-8", errors="replace").strip())
        except Exception as e:      # (one line that goes wrong doesn't end the reading)
            log.info("Couldn't use a line about the media: %s", e)


class PowerShellReader:
    """Runs the script hidden and passes its lines on. Windows PowerShell 5.1 (powershell.exe): it is on
    every Windows and can use the media controls; pwsh can't."""

    def __init__(self, on_line, cover_file=COVER_FILE):
        self._on_line = on_line
        self._cover_file = cover_file
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        from .winutil import NO_WINDOW
        try:
            self._cover_file.parent.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            log.info("No folder for the album cover: %s", e)
        text = script_text(os.getpid(), self._cover_file)
        encoded = base64.b64encode(text.encode("utf-16-le")).decode("ascii")
        self._proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        self._thread = threading.Thread(target=read_lines, args=(self._proc.stdout, self._on_line), name="album-reader", daemon=True)
        self._thread.start()

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stop(self) -> None:
        """Closes the script's input (which makes it end within about two seconds) and returns at once:
        the engine calls this from a frame, which mustn't wait. A thread of its own waits for the script
        and, if it doesn't end, ends this very process."""
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            proc.stdin.close()
        except OSError:
            pass
        threading.Thread(target=self._end, args=(proc,), name="album-reader-stop", daemon=True).start()

    @staticmethod
    def _end(proc) -> None:
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.kill()
        try:
            proc.stdout.close()
        except OSError:
            pass


# ---- the colors to show ------------------------------------------------------------------------

class AlbumColors:
    def __init__(self, reader_factory=PowerShellReader, load=read_palette, cover_file=COVER_FILE):
        self._factory = reader_factory         # (on_line) -> a reader with start(), alive() and stop()
        self._load = load                      # cover file -> palette (hex colors); raises when it isn't a picture
        self._cover_file = cover_file
        self._lock = threading.Lock()
        self._reader = None
        self._started = -1e9                   # when the reader was started
        self._retry_at = 0.0                   # no new start before this
        self._pause = RETRY_FIRST
        self._pending: tuple[list[str] | None, str, bool] | None = None   # (new palette or None, text, playing) from the reader, taken up in request()
        self._palette: list[str] = []          # the cover's colors ([] until one is known)
        self._from = neutral_slots()
        self._to = self._from
        self._t0 = -1e9
        self._text = ""                        # "Song – Artist", or "Nothing playing"
        self._playing = False
        self.starts = 0                        # readers started (for the tests)

    # -- the reader

    def running(self) -> bool:
        return self._reader is not None

    def _ensure(self, now: float) -> None:
        reader = self._reader
        if reader is not None:
            if reader.alive():
                if now - self._started >= STABLE:
                    self._pause = RETRY_FIRST      # (it has been well for a while)
                return
            log.info("The media reader stopped; starting it again in %d seconds", self._pause)
            self._reader = None
            self._drop(reader)
            self._retry_at = now + self._pause
            self._pause = min(self._pause * 2, RETRY_MAX)
        if now < self._retry_at:
            return
        reader = self._factory(self._on_line)
        try:
            reader.start()
        except Exception as e:      # (no PowerShell, no rights: try again later, not now)
            log.info("Couldn't start the media reader: %s", e)
            self._retry_at = now + self._pause
            self._pause = min(self._pause * 2, RETRY_MAX)
            return
        self._reader, self._started = reader, now
        self.starts += 1

    @staticmethod
    def _drop(reader) -> None:
        try:
            reader.stop()
        except Exception as e:
            log.info("Couldn't stop the media reader: %s", e)

    def release(self) -> None:
        """No light shows the look any more: the reader goes. (Called each idle frame; free when there is none.)"""
        reader, self._reader = self._reader, None
        self._pause, self._retry_at = RETRY_FIRST, 0.0
        if reader is not None:
            self._drop(reader)

    stop = release          # (the app quits: the same)

    # -- what the reader says

    def _on_line(self, line: str) -> None:
        """One line from the script. A broken, huge or odd one is ignored."""
        if not isinstance(line, str) or not line or len(line) > MAX_LINE:
            return
        try:
            data = json.loads(line)
        except ValueError:
            return
        if not isinstance(data, dict):
            return
        if data.get("none") is True:
            self._offer(None, "Nothing playing", False)
            return
        if "error" in data:
            log.info("Media reader: %s", str(data["error"])[:200])
            return
        title, artist = (str(data.get(k) or "").strip()[:TEXT_MAX] for k in ("title", "artist"))
        if not (title or artist):
            return
        colors = None
        if data.get("cover"):       # (the script says it saved a cover; it is only ever read from the one file in the data folder)
            try:
                colors = self._load(self._cover_file)
            except Exception as e:      # (cut off, not a picture: this song keeps the colors that were there)
                log.info("No colors from the cover: %s", e)
        self._offer(colors, " – ".join(x for x in (title, artist) if x), True)

    def _offer(self, colors, text: str, playing: bool) -> None:
        with self._lock:
            if colors is None and self._pending is not None:      # (two songs between two frames: a cover that was found isn't lost to a next song without one)
                colors = self._pending[0]
            self._pending = (colors, text, playing)

    # -- the colors

    def _shown(self, now: float) -> list[tuple[float, float, float]]:
        k = (now - self._t0) / GLIDE
        if k >= 1:
            return self._to
        k = max(0.0, k)
        k = k * k * (3 - 2 * k)       # (slow at both ends)
        return [tuple(a + (b - a) * k for a, b in zip(x, y)) for x, y in zip(self._from, self._to)]

    def _take(self, now: float) -> None:
        with self._lock:
            got, self._pending = self._pending, None
        if got is None:
            return
        colors, self._text, self._playing = got
        if colors and colors != self._palette:      # (nothing playing, or a cover that gave nothing: the colors stay)
            self._from, self._t0 = self._shown(now), now      # (from wherever a glide in progress has got to)
            self._palette, self._to = list(colors), slots(colors)

    def request(self, now: float) -> dict:
        """{"colors": five (r, g, b), "text": what plays}: the colors to show now. Called by the engine each
        frame while a light shows the look, which is the only thing that keeps the reader running."""
        try:
            self._ensure(now)
        except Exception as e:
            log.info("Couldn't keep the media reader going: %s", e)
        self._take(now)
        return {"colors": [tuple(int(round(v)) for v in c) for c in self._shown(now)], "text": self._text}

    def show_colors(self) -> list[str]:
        """The cover's colors for the light show: 2 to 5 different #rrggbb, or [] before any cover is known
        (the show then uses its usual colors). A cover with a single color gets a soft sand beside it, as the
        show needs two. Changes only when the cover does, never while the colors glide."""
        out = list(dict.fromkeys(self._palette))
        if not out:
            return []
        if len(out) < 2:
            out.append(NEUTRAL_PALETTE[2] if out[0] != NEUTRAL_PALETTE[2] else NEUTRAL_PALETTE[0])
        return out[:SLOTS]

    def describe(self) -> dict:
        """What the look's note shows: the song, and the colors the lights are gliding to."""
        with self._lock:
            pending = self._pending
        if pending:
            return {"text": pending[1], "playing": pending[2], "colors": list(pending[0] or self._palette)}
        return {"text": self._text, "playing": self._playing, "colors": list(self._palette)}
