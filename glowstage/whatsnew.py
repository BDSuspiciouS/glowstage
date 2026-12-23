"""What's new: a card on Home, once per version, after an update (Update now doesn't show GitHub's
release notes). Each line can take you to the new thing: "go" is what the window opens.

A new install doesn't get it: the welcome tour shows the app. Someone who updates does, until
the card's "Got it" marks the version as seen.
"""

from __future__ import annotations

import re

from .paths import VERSION

# go: "setup:<section>" (that part of Setup: automatic, phone, schedule, backups, games, lights, keyboard, app),
# "effect:<id>" (the effects panel, at that look), "sleep" (the sleep timer), "focus" (the focus
# timer), "breathe" (the breathing exercise), "countdown" (a new countdown), "automatic" (What's
# switched on), "search" (the quick search), "presets" (the Presets page), "presets:<button>" (that page, at that button:
# picture, turns), "show" (the Light show page), "show:colors" and "show:styles" (that page, at its colors or its music styles).
GOES = ("sleep", "focus", "breathe", "countdown", "automatic", "search", "pulse", "setup:pc", "show", "show:colors", "show:styles", "setup:automatic", "setup:phone", "setup:mqtt", "setup:schedule", "setup:backups",
        "setup:games", "setup:lights", "setup:keyboard", "setup:app", "presets", "presets:picture", "presets:turns")

NOTES: dict[str, list[dict]] = {
    "0.9.18": [
        {"title": "A light show on the beat", "go": "show",
         "text": "It keeps one tempo for a whole song and holds the beat through a break, so your lights are still on it when the drop comes."},
        {"title": "One music style per song", "go": "show:styles",
         "text": "The style is what the whole song sounds like, so your lights no longer change style when a verse sounds different."},
        {"title": "A light that doesn't answer", "go": "setup:lights",
         "text": "Its panel says what is wrong and what to check, and Try again really tries that light."},
        {"title": "One line per light and key", "go": "setup:keyboard",
         "text": "Setup → Lights and Setup → Keyboard are short lists. Click a line for everything about it."},
        {"title": "One list of what changed", "go": "automatic",
         "text": "What changed your lights, what did it, and Undo or Go back on every change you can take back."},
        {"title": "A preset something uses", "go": "presets",
         "text": "Deleting a preset or a group says what else uses it, and a time in Schedule whose preset is gone is marked."},
    ],
    "0.9.17": [
        {"title": "Automatic in one list", "go": "setup:automatic",
         "text": "Every automatic thing is one line that says when it happens and what your lights do, with its switch beside it."},
        {"title": "A schedule you can read", "go": "setup:schedule",
         "text": "A time opens as a small form, with one sentence that says what will happen and when it runs next."},
        {"title": "A tab for your keyboard", "go": "setup:keyboard",
         "text": "Your hotkeys, painting your keyboard and everything your keys can show are together in Setup → Keyboard."},
        {"title": "Music styles moved", "go": "show:styles",
         "text": "The AI that knows 400 music styles is in the settings of the Light show page now. It was on the Games tab."},
    ],
    "0.9.16": [
        {"title": "Short freezes fixed", "go": "setup:app",
         "text": "The window no longer waits for the disk or the network. When those were busy, Glowstage could stop responding for a few seconds."},
        {"title": "A calmer Setup", "go": "setup:lights",
         "text": "One line per light, game and time, what needs you first, and the rest behind one line that names it."},
        {"title": "Switch it off right there", "go": "automatic",
         "text": "What's switched on has a switch on almost every row, and tabs for what changed and what you can undo."},
        {"title": "Your presets first", "go": "presets",
         "text": "The ones you saved come first everywhere, and one you saved over or deleted comes back with Undo."},
        {"title": "Timers in one click", "go": "countdown",
         "text": "Pick a tile and it runs. The tile says when it ends, and a running timer is at the top with Stop."},
        {"title": "Search answers first", "go": "search",
         "text": "Ctrl+K: type bright, color or the name of a brand, and the right answer is on top."},
        {"title": "A shorter phone remote", "go": "setup:phone",
         "text": "Your presets, Undo and what runs fit on about one screen, with a field to find a preset."},
    ],
    "0.9.15": [
        {"title": "Your lights first", "go": "setup:lights",
         "text": "Home shows your lights without scrolling, under one status line, and Setup → Lights starts with them too."},
        {"title": "One kind of switch", "go": "setup:automatic",
         "text": "Every on/off setting is the same switch; ticks are left only for picking items from a list."},
        {"title": "Glowstage starts again", "go": "setup:app",
         "text": "If Glowstage ever stops responding, Glowstage Service starts it again, and Home says when it did."},
        {"title": "Lights before you sign in", "go": "setup:app",
         "text": "The service waits up to a minute for slow lights, and Setup → App says how it went the last time."},
        {"title": "Ready-made times", "go": "setup:schedule",
         "text": "Add a time to the schedule from a few picks: wake up on weekdays, lights off at midnight, fade off at bedtime."},
        {"title": "A calmer phone remote", "go": "setup:phone",
         "text": "The phone's Lights and More tabs are one row per light and part, with its state; a tap opens it."},
        {"title": "Contrast themes", "go": "setup:app",
         "text": "With a Windows contrast theme, every control keeps its edge and shows its state in the theme's colors."},
    ],
    "0.9.14": [
        {"title": "A real Windows app", "go": "setup:app",
         "text": "Install Glowstage with its setup: Program Files, the Start menu, Windows' list of apps and an uninstaller."},
        {"title": "Glowstage Service", "go": "setup:app",
         "text": "Starts OpenRGB without a prompt, puts updates in place and starts Glowstage again after a crash."},
        {"title": "Lights before you sign in", "go": "setup:app",
         "text": "With the service, the PC's lights come back in their last colors before you sign in, and go off at shutdown."},
        {"title": "A calmer Setup", "go": "setup:schedule",
         "text": "Six tabs, a line per setting and the rest under How it works; each scheduled time is one line."},
        {"title": "Find any setting", "go": "search",
         "text": "Type in the field at the top of Setup, or press Ctrl+K, and go straight to the setting you mean."},
        {"title": "A calmer phone remote", "go": "setup:phone",
         "text": "Tabs at the bottom, and whatever runs shows on every tab with its Stop."},
        {"title": "No more freezes", "go": "setup:app",
         "text": "Opening the window from the tray could freeze Glowstage. Fixed, and parts that gave up after one error keep trying."},
    ],
    "0.9.13": [
        {"title": "Album colors", "go": "effect:album_colors",
         "text": "Your lights take the colors of the cover of whatever your PC plays, and the light show can too."},
        {"title": "Rain and poor air", "go": "setup:automatic",
         "text": "A light of your choice turns soft blue when rain is on the way, or amber to magenta while the air outside is poor."},
        {"title": "Tell the house you're busy", "go": "setup:automatic",
         "text": "A light by your door turns red while you're busy or on a call, and soft green when you're free."},
        {"title": "Schedules that glide", "go": "setup:schedule",
         "text": "Glide into a preset over up to an hour, fade the lights off at bedtime, or skip just the next time."},
        {"title": "Dim when you're idle", "go": "setup:automatic",
         "text": "Like a phone screen, your lights dim when you leave the PC alone for a while and come back at the first key."},
        {"title": "Bigger text", "go": "setup:app",
         "text": "Make the whole window bigger, up to 150%, or a little smaller, with Ctrl+= and Ctrl+- too."},
        {"title": "Shelly lights and WLED segments", "go": "setup:lights",
         "text": "Shelly color lights join in without a cloud, and each segment of a WLED can be a light of its own."},
    ],
    "0.9.12": [
        {"title": "A countdown in light", "go": "countdown",
         "text": "Start a kitchen timer from Home, the tray or your phone: your lights pulse orange when the time is up."},
        {"title": "Break reminders", "go": "setup:schedule",
         "text": "Your lights remind you softly to look away, stand up or drink some water, counting only time at the PC."},
        {"title": "When the internet is down", "go": "setup:automatic",
         "text": "A light of your choice turns a dim orange-red while the internet is gone, so you know it's not the game."},
        {"title": "Schedules on a date", "go": "setup:schedule",
         "text": "A look for a birthday or Christmas Eve every year, or just once for a party next Saturday."},
        {"title": "What's switched on", "go": "automatic",
         "text": "One list of everything that can change your lights by itself, with a way to each setting."},
        {"title": "Paste colors", "go": "show:colors",
         "text": "Paste hex codes, rgb() or a coolors.co link, and use those colors in the light show or a look."},
        {"title": "Color-blind friendly signals", "go": "setup:app",
         "text": "Signals that ask you to tell red from green can use orange and blue instead, and status dots differ in shape."},
    ],
    "0.9.11": [
        {"title": "Signed updates", "go": "setup:app",
         "text": "Glowstage installs an update only when it carries its maker's signature, so nobody else can slip one in."},
        {"title": "OpenRGB out of reach", "go": "setup:pc",
         "text": "Running as administrator, OpenRGB now starts from Program Files, where other programs can't change it."},
    ],
    "0.9.10": [
        {"title": "Pulse with the music", "go": "pulse",
         "text": "Any look can swell gently with the beat, and the light show can listen to one program: Spotify, not Discord."},
        {"title": "New looks", "go": "effect:weather",
         "text": "The weather outside, your app's or Windows' own color, Matrix, Starfield and a disco ball."},
        {"title": "Breathe with your lights", "go": "breathe",
         "text": "A calm few minutes: your lights brighten as you breathe in and dim as you breathe out, then go back as they were."},
        {"title": "Messages, doorbells and alarms", "go": "setup:automatic",
         "text": "A message on the taskbar, the doorbell or a smoke alarm: your lights show it, each in its own color."},
        {"title": "Elite Dangerous, War Thunder, Gran Turismo 7", "go": "setup:games",
         "text": "Your cockpit in your room, rev lights from your PlayStation, and a look for each OBS scene while you stream."},
        {"title": "Your keyboard, key by key", "go": "setup:keyboard",
         "text": "Paint every key its own color, mute your microphone with one key, and see the volume and your timers on it."},
        {"title": "Fireworks for New Year's Eve", "go": "setup:schedule",
         "text": "A Fireworks look, and if you like your lights count down the last ten seconds of the year and burst at midnight."},
    ],
    "0.9.9": [
        {"title": "Rev lights for racing games", "go": "setup:games",
         "text": "Forza, F1, iRacing and Assetto Corsa fill your room like a rev counter, and F1's start lights come on above your desk."},
        {"title": "Ctrl+K understands you", "go": "search",
         "text": "Type \"desk red\", \"30%\", \"storm\", \"sleep 45\" or \"pause 1h\" and press Enter."},
        {"title": "Someone's home, while you're away", "go": "setup:schedule",
         "text": "On holiday, your room's lights come on in the evening and go off at night, a little different every day."},
        {"title": "WiZ, Razer and SteelSeries", "go": "setup:lights",
         "text": "WiZ bulbs on your network, and Razer and SteelSeries devices through Synapse or GG when those hold them."},
        {"title": "Your colors, and presets to share", "go": "effect:wave",
         "text": "Most looks take 2 to 5 colors of your own, and a preset copies as a short code to share."},
        {"title": "A light look, and lamps left alone", "go": "setup:app",
         "text": "The window in light or dark, or like Windows. Lock a lamp and only you change it."},
        {"title": "Quicker, and easier with a keyboard", "go": "setup:app",
         "text": "Glowstage starts faster and uses less memory, and the color wheel, the stage and every dialog work with the keys."},
    ],
    "0.9.8": [
        {"title": "Snowfall, Holiday lights, Candy cane", "go": "effect:snow",
         "text": "Three looks for December, and Fireflies, Rain, Plasma and Sunset for any evening."},
        {"title": "Your own groups", "go": "setup:lights",
         "text": "Desk, Bed, Living room: each with its own switch, brightness and colors, on Home and your phone."},
        {"title": "Colors from a picture", "go": "presets:picture",
         "text": "Pick a photo, take one with your phone, or use your wallpaper: your lights take its main colors."},
        {"title": "The light show in your colors", "go": "show:colors",
         "text": "Pick 2 to 5 colors and the show keeps all of its moves. It can listen to a microphone too, if you like."},
        {"title": "League of Legends, Dota 2, Rocket League", "go": "setup:games",
         "text": "Your side's color, your health or boost across the lights, a flash for every kill or goal."},
        {"title": "On air with OBS", "go": "setup:automatic",
         "text": "While you stream or record, your lights take a preset: one light red like an ON AIR sign."},
        {"title": "A night limit, and softer flashes", "go": "setup:schedule",
         "text": "Keep every light dim at night, whatever switches it on, or turn every flash into a soft swell."},
    ],
    "0.9.7": [
        {"title": "Quick search", "go": "search",
         "text": "Press Ctrl+K and type a few letters: switch on a preset, open a light, jump to any setting. Press ? for every shortcut."},
        {"title": "Phone remote", "go": "setup:phone",
         "text": "Scan a code and control every light from your phone, on the same Wi-Fi."},
        {"title": "Wake up with a sunrise", "go": "setup:schedule",
         "text": "Your room's lights come up slowly before you get up, and schedules can follow sunset all year."},
        {"title": "Screen + sound", "go": "setup:automatic",
         "text": "In any game your lights follow the screen and flash with every shot or explosion, on the side it came from."},
        {"title": "Typing ripples", "go": "effect:typing",
         "text": "Every key you press lights up and sends a ripple across your keyboard."},
        {"title": "A look per app, and for calls", "go": "setup:automatic",
         "text": "Focus while Photoshop is open, a soft light while you're on a call: back to your own look afterwards."},
        {"title": "Backups", "go": "setup:backups",
         "text": "A copy of your presets and settings for each day, and a file to take them to another PC."},
    ],
}


LIMIT = 7       # lines on the card: more and it stops being a glance


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version))


def card(settings: dict, version: str = VERSION) -> dict | None:
    """The card to show now, or None: {"version", "items"}, and "since" when it covers more than
    one version. Someone who skipped a version (0.9.6 straight to 0.9.8) sees what's new in both,
    the newest first."""
    seen = settings.get("seen_version") or ""
    if seen == version:
        return None
    if seen:
        versions = sorted((v for v in NOTES if _key(seen) < _key(v) <= _key(version)), key=_key, reverse=True)
    else:   # from before versions were noted: only this one's news
        versions = [version] if version in NOTES else []
    items = [item for v in versions for item in NOTES[v]][:LIMIT]
    if not items:
        return None
    out = {"version": version, "items": items}
    if len(versions) > 1:
        out["since"] = seen
    return out


def first_run(settings: dict, version: str = VERSION) -> bool:
    """A new install (the welcome tour still to come): nothing is new to it. True when that
    changed the settings."""
    if not settings.get("seen_version") and not settings.get("setup_done"):
        settings["seen_version"] = version
        return True
    return False
