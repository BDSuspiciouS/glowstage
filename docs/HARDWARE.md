# Hardware notes

## PC lighting through OpenRGB

- **Fans and pumps on motherboard ARGB headers** each get their own fader. ARGB fans can't report how many LEDs they have, so set the count per header under *Settings → Lights* (for example: three 8-LED fans on one header = 24). Many fans have 8 LEDs (e.g. Corsair RS120 ARGB); others have 12-24.
- **Windows Dynamic Lighting** (*Settings → Personalization → Dynamic Lighting*) should be off. Some motherboard RGB chips also offer themselves to Windows, and while Windows owns them, nothing else can drive the ARGB headers.
- **RAM lighting** (e.g. Corsair Vengeance RGB) needs OpenRGB running as administrator with the PawnIO driver. Under *Settings → PC lighting*, press **Restart as administrator** and approve the prompt once: Glowstage then registers a scheduled task (`Glowstage\OpenRGB`, "run with highest privileges") and starts OpenRGB through it without asking again.
- **Corsair Commander Core**: just before starting OpenRGB, Glowstage asks it how many LEDs each RGB port has and sizes its channels to match (OpenRGB on its own leaves them at 0, which leaves fans dark or glitching).
- **Gigabyte boards with an ITE IT5711 RGB chip**: if the ARGB headers stop responding and the chip shows up as USB `048D:57DB` ("ITE Upgrade Mode"), it is stuck in its firmware bootloader; Gigabyte's "IT5711 RGB lighting controller firmware upgrade package" from the board's support page restores it.
- **Lights still on after shutdown**: Glowstage switches every light off when Windows shuts down. If fans or the pump still glow afterwards, the board powers its ARGB headers in standby with its own lighting: set the BIOS option for LEDs in sleep/soft-off to Off (Gigabyte: "LEDs in Sleep, Hibernation, and Soft Off States"), or enable ErP.

## ASRock Radeon graphics cards

OpenRGB doesn't support them; Glowstage drives them directly over the card's I2C bus through the AMD driver, with the commands SignalRGB's ASRock plugin uses (address `0x36` on the OEM line). Every color command makes the card's LEDs blink briefly, so the card shows a still frame of an effect instead of animating it (its fader says "· still"), and only gets new commands when the color, brightness or power changes.

## Keyboards

QMK keyboards that speak SignalRGB's lighting protocol show up by themselves when connected by cable (not over 2.4 GHz or Bluetooth), with every key on its own. Keys are ordered left to right so waves and chases sweep across them; *Built-in effects → Keyboard's own lighting* hands the keyboard back to its own effects. Don't run SignalRGB at the same time.

**Keys that show things.** On a keyboard Glowstage knows the keys of (the MCHOSE GX87, Razer keyboards through Synapse, and OpenRGB keyboards that name their keys), single keys can show things on top of any look: Caps Lock and the other lock keys, the muted microphone, the volume on the number row, timers on F1 to F12, your game keys, your hotkeys, and your signals. For the signals, *Show my signals on keys of my keyboard* (Setup → App → Your keyboard, off until you switch it on) lets busy, internet down, rain on the way and a low battery each light one key, steadily, in the same colors as on a light. They start on Insert, Home, Page Up and Page Down, and you can pick another key per signal (Pause, Insert, Home, Page Up, Page Down, Delete, End, Print Screen or Esc) or none. The lock keys and the mute key win when they want the same key. A signal still has to be switched on where you set it up (Setup → Automatic), except that busy needs only a light or a key, so with just a keyboard *I'm busy* works. Without such a keyboard, a signal needs a light.

## WLED

Synced effects stream over UDP (DNRGB). The stream never times out on the strip: if WiFi drops a few frames, the strip holds the last frame instead of falling back to its own look. A weak WiFi signal shows up as stutter; moving the controller or its antenna helps.

**Segments as lights.** If one WLED runs several strips as segments (desk, shelf, behind the TV), switch on *Use its segments as separate lights* (Setup → Lights, on the first row of that WLED, off until you switch it on). Each segment then becomes a light of its own, named after the controller ("Desk strip – Shelf"), with its own color, brightness, WLED effect, place on the stage and place in groups, presets and schedules. What to expect:

- The light show, screen sync and Glowstage's own looks still reach the controller as one smooth stream, and two segments can play two different looks at once. A segment that isn't playing the look keeps its color meanwhile.
- **Master brightness:** with segments on, Glowstage keeps WLED's master brightness at full and dims each segment itself, so each segment's brightness is its own. Leave the master at full in WLED's own app too: Glowstage sets it back to full with its next command.
- Switching it on gives every segment the look the light had; switching it off merges them back into one light and leaves nothing behind in your groups or presets.
- A segment you add or remove in WLED's own app is picked up within about a minute.

## Philips Hue

Glowstage talks to the Hue bridge on your own network (found automatically; press the link button, then **Pair**), never to the Hue cloud.

**Scenes.** With a bridge added, **Presets → Import Hue scenes** lists the scenes you made in the Hue app, with their room, a strip of their colors and which of their lights Glowstage has. Tick the ones you want and each becomes a preset like "Relax (Living room)" that sets only the scene's lights. Whites stay real whites, a light the scene switches off stays off, lights Glowstage doesn't have (never added, or hidden) are named and left out, and a name you already use gets a 2. The button only shows once a Hue bridge is added, and it only asks that bridge. Temporary scenes the Hue app makes for a moment aren't listed.

If a Hue light keeps dropping off, put the bridge on a network cable instead of Wi-Fi, check that its Zigbee channel doesn't clash with your Wi-Fi channel, and give the bridge a fixed address in your router.

## Nanoleaf

Press **Pair** on its fader, hold the controller's power button for 5-7 seconds until the panels flash, then press **Pair** in the dialog.

**Touch actions** *(beta)*. Nanoleaf Shapes, Canvas, Lines and Elements panels feel a touch, and Glowstage can do something for it. Under *Setup → Lights*, on the Nanoleaf's row, switch on *Touch actions* (off until you do) and pick what each gesture does: a tap, a double tap, or a swipe up, down, left or right. Each gesture can do nothing, switch to a preset you pick, go to the next preset, switch all lights or the light show on or off, make the lights 10% brighter or darker, toggle *I'm busy* and *I'm free*, or start a 10-minute countdown. To start with, a double tap switches all lights on or off and the rest do nothing.

- **Where the touches come from:** the panels' own event stream on your network. Glowstage keeps one connection open to each Nanoleaf that has touch actions on and answers, reconnects by itself if it drops (slowly when something is wrong), and sends nothing to the panels over it. Nothing leaves your network. It needs a paired Nanoleaf that is online.
- **Double taps:** when a light has an action for the double tap, a single tap's action waits a moment to see whether a second tap follows, and only the double tap's action runs. Without a double tap action a single tap runs at once.
- **Undo:** each touch is one Undo step and shows in *Why did my lights change?* as "Touch on" and the light's name. Lights you leave alone stay as they are.
- **Beta:** this is new and hasn't been tested on every panel type. If a gesture does nothing or the wrong thing, please open an issue with your Nanoleaf model.

## Shelly

Shelly color lights *(beta)* are found by themselves on your network and driven locally, with no Shelly cloud and no account. Supported: Gen1 Shelly Bulb RGBW and RGBW2 (in color mode), and Gen2 and newer (Plus, Pro, Gen3, Gen4) outputs set up as RGB or RGBW, such as the Plus RGBW PM. You get colors, brightness, switching on and off, every Glowstage look and the light show. White-only Shellys (dimmers, relays, the Duo) are not color lights and are left out. Shellys are slow, so effects reach them a few times a second and the light show gives them calmer looks.

**Login:** a Shelly with *Restricted login* switched on needs a password, and Glowstage doesn't handle passwords. It still finds the light but shows "Restricted login is on". Switch it off in the Shelly app (device settings); Glowstage looks again every couple of minutes. An RGBW2 must be in color mode, not white mode.

**Real white:** a Shelly with a white channel (the Bulb RGBW, the RGBW2, and a Plus or Pro output set up as RGBW) makes whites with that channel, see *White LEDs* below. Set up as plain RGB it mixes them from red, green and blue.

Not tested on real Shelly hardware yet: if your model misbehaves, please open an issue.

## White LEDs

Many smart lights have white LEDs next to the red, green and blue ones, and a white made by those is brighter and cleaner than one mixed from red, green and blue. With *Use the white LEDs of lights that have them* (Setup → Lights, on by default), *Warm white*, *Reading*, *Follow the sun*, the wake-up's warm white and any other plain white go to the white LEDs as a real color temperature, on:

- Philips Hue lights that can tune their white (color and white ambiance),
- LIFX bulbs (not the multi-zone strips and beams, which keep a white mixed from their zones),
- WiZ lights that can tune their white,
- Govee, Yeelight and Nanoleaf lights,
- Shelly lights with a white channel (RGBW), which have no temperature to set, so they get the neutral part of a white from that LED.

Only plain whites change. Every other color, the light show, screen sync and the moving looks are sent as before. A white far outside what a light can make (a 1800 K amber on a light that starts at 2200 K) is shown as a color, as before. To go back to the old mixed white, untick the setting.

## Lights that keep dropping off

While Glowstage runs it counts how often each light stops answering and comes back (a PC that sleeps, or several lights going at once because the router or a bridge restarted, doesn't count). From three times in 24 hours Home shows a quiet note with advice for that kind of light, and *Check my setup* gets a row for it. Nothing is saved or sent. The advice is mostly the same everywhere: give every network light a fixed address in your router (a DHCP reservation) and keep it close to the router; for WLED, switch off Wi-Fi sleep and use 2.4 GHz; for lights inside your PC, try another USB port on the PC itself, not on a hub.

