<p align="center">
  <img src="docs/images/banner.png" alt="Glowstage: light shows for your PC and room lights" width="100%">
</p>

<p align="center">
  <a href="https://github.com/BDSuspiciouS/glowstage/releases/latest"><img alt="Latest version" src="https://img.shields.io/github/v/release/BDSuspiciouS/glowstage?label=version&color=ff2f92&style=flat-square"></a>
  <a href="https://github.com/BDSuspiciouS/glowstage/releases"><img alt="Downloads" src="https://img.shields.io/github/downloads/BDSuspiciouS/glowstage/total?color=6e5bff&style=flat-square"></a>
  <img alt="Windows 10 and 11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-2a9bff?style=flat-square">
  <a href="LICENSE"><img alt="License: GPL-3.0" src="https://img.shields.io/badge/license-GPL--3.0-3bff8a?style=flat-square"></a>
  <a href="#support-glowstage"><img alt="Support Glowstage" src="https://img.shields.io/badge/support-%E2%9D%A4-ff7aa8?style=flat-square"></a>
</p>

<p align="center">
  <b>Turn your room into a stage.</b> Glowstage drives your PC's RGB, your LED strips and your smart lights together<br>
  and puts on a festival-style light show to whatever your PC plays: Spotify, YouTube, games.<br>
  No microphone needed, no cloud, no account. Free and open source.
</p>

<p align="center">
  <a href="https://github.com/BDSuspiciouS/glowstage/releases/latest"><b>⬇&nbsp; Download for Windows</b></a>
  &nbsp;·&nbsp; <a href="#supported-lights">Supported lights</a>
  &nbsp;·&nbsp; <a href="#support-glowstage">Support the project</a>
</p>

<p align="center">
  <img src="docs/images/light-show.png" alt="The Light show page: every light on a stage, glowing in its live colors, with what the AI hears" width="92%">
</p>

## What it does

- **A real light show, not a VU meter.** A virtual lighting operator locks onto the beat, counts bars and phrases, hears build-ups coming, holds its breath before the drop and hits it on the one. It learns the song while it plays, so the second chorus looks like the first. Tuned on an hour of real house, afro, amapiano, rap and pop. Switch on *Start by itself* and it begins when music plays and hands your lights back when it stops.
- **It knows what it's listening to.** An offline AI recognises the genre (built in, or with one click an enhanced AI that knows 400 music styles) and every genre gets its own choreography: step chases for techno, a disco floor for house, everything glowing with the 808 for hip-hop, slow washes for chill. Colors follow the chords, your own (pick a few and the whole show stays in them), or the cover of the song that plays (Light show → *Colors* → *From the album cover*).
- **Only the music, not the voices.** Let the light show listen to one program, Spotify say, and Discord voices, game sounds and notification dings no longer move your lights (Light show → *Listen to* → *One program*).
- **One stage for the whole room.** Chases run from the strip above your monitor over the keyboard to the fans in your case. Drag lights into place on the stage, and choose which ones join the show. Switch on *Flow* and the everyday animations run across the stage too: one rainbow, one comet from light to light.
- **One WLED, several lights.** If one WLED runs several strips (desk, shelf, behind the TV) as segments, *Use its segments as separate lights* (Setup → Lights, open the WLED's line; off until you switch it on) makes each segment a light of its own, with its own color, brightness, WLED effect and place on the stage and in groups, presets and schedules. The light show and screen sync still reach the controller as one smooth stream.
- **Lights that follow your screen.** With Screen sync every light takes the part of the picture where it sits: the strip above your monitor runs along with a film or a game from left to right, a bulb takes the screen's color as a whole. With more than one display, pick the one to follow, or let it follow wherever a game or video plays full screen. Films with black bars light the edges of your setup from the picture, not the bars.
- **Every game flashes along.** *Screen + sound* follows your screen, and every shot or explosion flashes the lights on the side it came from: a shot on your left lights the left of your setup. Never more than three flashes a second. Sensitive to flashing light? *Soften flashes* turns every flash, in games, storms and the light show, into a soft swell. Hard to tell red from green? *Color-blind friendly signals* makes the colors that mean something (a muted microphone, rev lights, OK to wake, the focus timer's break) orange and blue instead.
- **Your room plays along with Counter-Strike 2.** Your team's color, your health as a bar across the lights, white when you're flashed, the bomb blinking ever faster, a pop for every kill. It uses Valve's own game state integration, so nothing touches the game and it's safe for VAC (Setup → Games).
- **And with League of Legends.** Your side's color, your health across the lights, a grey glow that fills back up while you wait to respawn, a gold flash for every kill, your team's dragons in their own color, and gold when you win. It asks Riot's own Live Client Data API, which the game offers on your PC while you play (Setup → Games).
- **And racing games.** In Forza, F1, iRacing, Assetto Corsa (Competizione), Automobilista 2, Project CARS 2 and 3, BeamNG.drive, Live for Speed, DiRT, GRID and Gran Turismo 7 on your PlayStation your lights fill up like a rev counter, green to red with a blue pulse at the limiter, and F1's five red start lights come on across your setup. The games send it themselves, an option in their settings (iRacing and Assetto Corsa need nothing set up).
- **And Rocket League.** Your team's color, your boost across the lights, a sweep for every goal. Through Psyonix's own Stats API (Steam or Epic).
- **And Dota 2.** Your side's color, your health across the lights, and the map's day and night in your room: brighter and warmer by day, dimmer and bluer at night. Kills flash gold, Roshan purple and gold. Through Valve's game state integration, like CS2.
- **And Elite Dangerous.** The dim orange of your cockpit, redder with your hardpoints out, deep blue in supercruise, streaks of light across the room for a hyperspace jump, red when your shields drop and gold for a kill. Glowstage only reads the files the game writes itself, so there's nothing to set up (Setup → Games).
- **And War Thunder.** Your throttle, or your tank's revs, as a bar across the lights, white-hot on WEP, amber when fuel runs low, and with your in-game name gold for your kills. The game itself offers this on your PC, so there's nothing to set up (Setup → Games).
- **Any look can breathe with the music.** Switch on *Pulse with the music* and a rainbow, a candle or a plain warm white swells gently on each beat of what your PC plays, without becoming a light show. It never goes dark or flashes, and in silence your light simply shows its own brightness.
- **Your PC's pulse.** With *PC load* your lights fill up like a bar as your PC gets busy, from calm to hard at work, and the graphics card shows its own load.
- **Your keyboard ripples as you type.** With *Typing ripples* every key you press lights up and sends a ripple across the keyboard, and your other lights glow where the key sits. It only looks at which key is down while the look runs, and keeps and sends nothing.
- **A heat map of your typing.** *Key heat* warms every key you press a little, so the keys you use most glow warm and the rest stay cool, from deep blue through teal and yellow to orange-red (or through your own colors), and it all cools slowly, in about a minute. It stays on your PC: only where the keys sit is kept, in memory for the look, and nothing is saved or sent.
- **Snow, holiday lights and fireworks.** For December, *Snowfall*, *Holiday lights* (the classic string of colored bulbs, each twinkling on its own), *Candy cane* and *Fireworks*: rockets rise across your setup and burst into color, never more than three flashes a second. And if you like, on New Year's Eve your lights count down the last ten seconds of the year and burst into fireworks at midnight (Setup → Schedule).
- **Calm looks for the evening.** *Candle* flickers like a row of candles, *Ocean* rolls slow waves, *Lava lamp* drifts warm blobs, *Fireflies* glow and drift through a summer dusk, *Rain* runs down your lights, *Plasma* and *Sunset* flow slowly, and *Thunderstorm* lets lightning strike now and then, never more than three flashes a second.
- **And for a night in.** *Matrix* lets green code rain down your lights, *Starfield* flies you through space from the middle of your setup outwards, and *Disco ball* throws its spots slowly around the room; in your own colors if you like.
- **Light that follows the sun.** *Follow the sun* lights your room like the day outside: cool and bright at noon, golden as the sun sets, warm in the evening and a low amber glow at night. It knows when the sun rises and sets where you live from Windows' region setting, without location access or the internet.
- **The weather outside.** A look that shows the weather where you live: warm sun, drifting clouds, rain, snow, fog or a thunderstorm, dimmer and bluer at night. It asks Open-Meteo every 15 minutes while it's on, for your town or the middle of your country, and sends nothing else.
- **The app you're in.** A look in the color of the program you're using: Discord's blurple while you chat, Spotify's green, your editor's blue; any other program by the color of its own icon. It glides to the next color when you switch. Or *Windows accent color*: the color of your Start menu and taskbar, following it when you change it. Or *Album colors*: the colors of the cover of whatever you're playing, in Spotify, a browser or any player Windows shows in its media flyout, gliding to the next cover when the song changes.
- **Presets for every moment.** Focus, Reading, Cozy, Gaming, Movie and more, each lighting your PC and your room its own way. Save your own with one click, for every light or only some (a room preset leaves your PC alone), share one as a short code, or take the colors of a photo, one you snap with your phone, or your wallpaper (and follow it when it changes), or paste a palette (hex codes or a coolors.co link). Let a few take turns by themselves, every few minutes. Run them from the tray or a hotkey, on a schedule (*Cozy* 30 minutes before sunset, *Late night* at 23:00, everything off at 1:00, *Party* every year on your birthday), or automatically: *Gaming* when a game goes full screen, *Movie* for a full-screen video, *Focus* while Photoshop is open or while you're on a call, an ON AIR light while you stream in OBS (or a look for each OBS scene), and back to your own look afterwards.
- **Your Hue scenes as presets.** Once a Hue bridge is added, *Import Hue scenes* on the Presets page lists the scenes from the Hue app; tick the ones you want and each becomes a preset that sets only that scene's lights (whites stay real whites). It only asks the bridge on your own network.
- **A focus timer you see in your lights.** Work for 25 minutes, then a 5 minute break, a few rounds: your room turns a calm soft green for the break, so you notice from the corner of your eye that it's time to get up, and comes back as it was afterwards.
- **Everything from the icon by the clock.** Right-click it and you never need the window: a *Stop* for whatever runs (a countdown, the sleep timer, the light show), all lights on or off, *Lights* with every group and light ticked when it is on (a click switches it), your presets, *Timers*, brightness, and *Undo* that says what it takes back.
- **A kitchen timer in light.** Tea, pizza, laundry: start a *Countdown* (up to three at once, each with a name if you like) from Home, the tray, Ctrl+K or your phone, and when the time is up your lights pulse orange every 30 seconds until you press *Done*.
- **Breaks, gently.** Switch on *Break reminders* and your lights remind you softly to look away from the screen, stand up or drink some water, counting only the time you're actually at the PC.
- **Breathe with your lights.** A calm few minutes between two games or before sleep: your lights brighten slowly as you breathe in and dim as you breathe out (Calm, Box or 4-7-8), then go back as they were. From Home, Ctrl+K ("breathe 5"), the tray, a hotkey or your phone.
- **A sunset at night, a sunrise in the morning.** At bedtime the sleep timer fades your lights out slowly (by itself at a set time too, from a schedule, and a schedule can glide into a preset over up to an hour), and a night limit keeps every light dim until morning, whatever switches it on. In the morning *Wake up slowly* brings your room's lights up before your alarm, from a dim deep red through amber to bright warm white. And *Quiet hours* keep anything from flashing by itself at night (a smoke alarm still shows), and with them on the light show plays calmer too: no strobes, beats that swell instead of flash, and 60% of the intensity you set, gliding in and out over about 20 seconds (Light show → *Calmer at night*, on by default, and only when quiet hours are on). *OK to wake* is a bedside lamp for a child who can't tell the time yet: one light of your choice stays a dim amber from bedtime ("stay in bed") and fades to a calm green at the wake time ("you can get up"), then goes back to how it was. Wake-up, the night limit, quiet hours and OK to wake are in Setup → Schedule.
- **Schedules that fit your day.** In Setup → Schedule an entry can fade your lights off over 15 to 60 minutes, act on only some of them (the PC's, the room's or one of your groups), glide into a preset over up to an hour, run a few minutes later than its time (*Up to 5, 15, 30 or 60 min later*, so it isn't the same minute every evening), or skip just the next time (*Skip the next one*). Entries can also be on a date, every year or once. *Coming up* on Home lists what your lights will still do in the next 24 hours (schedules, the night limit, timers and more), with *Skip* for a schedule's next time.
- **Your PC and your room, apart or together.** Each group has its own brightness, switch and colors, so you can dim the room and keep the PC bright, and you can make your own groups (*Desk*, *Bed*, *Living room*). *Gradient* blends two colors along each light or across the room, most looks take your own colors, whites go from 2200 K candlelight to 6500 K daylight, and *Pick from screen* takes a color from anything on your screen. *Balance* makes a strip's bluish white match your bulbs, or tames a light that's brighter than the rest.
- **Copy a look to other lights.** In a light's *Color & effects* choose *Copy to other lights…* and put its color or effect, with its speed, colors and pulse, on all lights, your PC or room, one of your groups or a few lights you pick (its brightness too, if you tick that). One *Undo* takes it back. A look a light can't show, like *My keyboard* on a bulb, becomes the nearest color; offline lights and lights you leave alone are skipped, unless you pick a locked one yourself.
- **A light that follows another light.** In a light's *Color & effects*, the look *Same as another light* shows live what another light shows: the desk lamp follows the keyboard's look, a bulb follows the TV backlight's screen sync. Lights of different lengths are stretched or averaged to fit. Only the look is copied, not what sits on top of it (the muted microphone's red, busy), and two lights can't follow each other, not even through others.
- **Everything a few keys away.** Press Ctrl+K and type a few letters to switch on a preset, open a light or jump to a setting, or just say it: "desk red", "30%", "storm", "sleep 45". Say it for later too: "at 21:00 cozy", "in 20 min off", "tomorrow 7:00 wake 30" (up to a week ahead; it becomes a one-day schedule in Setup → Schedule, and *Undo* takes it back). Keys 1 to 9 pick your presets, hotkeys work from any program (choose your own, macro keys too), and *Undo* puts your lights back when you change your mind, up to ten steps back (with *Redo*). The tray icon glows in your lights' color, and the window comes in dark or light, or follows Windows. Forgot which key does what? Switch on *Hotkeys glow* (Setup → Keyboard), then hold the modifiers of your hotkeys for a moment and their keys light up on your keyboard. Forgot what you switched on? *Automatic: … things on* on Home lists everything that can change your lights by itself, with a link to each setting. Did your lights change by themselves? *Last change* on Home (or *Why did my lights change?* in Ctrl+K) says what changed and what did it (a schedule, a game, your phone, a hotkey, the night limit), and which pulse or signal you saw (a program wanting your attention, a countdown, a break reminder, the internet going down), for the last 30 changes, and only until Glowstage closes. A change you made yourself has *Undo* or *Go back* on its line, to put your lights back as they were before it.
- **Someone's home while you're away.** On holiday with the PC on, your room's lights come on in the evening and go off at night, a little different every day, so it looks like someone's home.
- **From a shortcut or a Stream Deck.** `Glowstage.exe --preset "Movie night"`, `--off` or `--brightness 40` changes your lights without opening the window; each preset can put a shortcut to itself on your desktop. And `--flash "#00e05a"` (or the link `/do/flash/00e05a`) makes your lights a notification: a soft pulse when Home Assistant's doorbell rings or a download is done, then they go on as they were.
- **In Home Assistant.** With an MQTT broker (the Mosquitto add-on), every Glowstage light, the RGB inside your PC too, shows up in Home Assistant as a light of its own: on and off, brightness, color and your looks as effects, for its automations, dashboards and voice assistants, next to a *Preset* to pick, a *Light show* switch and *All on* and *All off* buttons. It also gets a *Glowstage busy* switch and read-only sensors for the signals you've switched on: internet down, rain on the way, a laptop's charger and battery, a muted microphone and lights dimmed for being idle (Setup → Home Assistant (MQTT)).
- **Mute your microphone with one key.** It mutes the microphone for every program at once, and a key on your keyboard or a light turns red for as long as it's muted.
- **Paint your keyboard.** On a picture of your keyboard, give every key its own color, a click or a drag at a time, or a whole group at once (letters, WASD, the arrows), and keep it as the look *My keyboard*, also in presets (open it in Setup → Keyboard or in the keyboard's *Color & effects*). Caps Lock, the mute key, the volume and your timers still show on top.
- **See the volume on your keyboard.** Change the volume and the number keys 1 to 0 fill up like a bar for a moment, on top of any look, and turn red while the sound is muted. And F1 to F12 can count down your focus or sleep timer.
- **Your game keys light up.** While you play, W, A, S and D glow on top of your look (add Space, Shift, Ctrl, Q E R F, 1 to 5 or the arrow keys), and a few seconds after the game is gone they are back to normal. Off until you switch it on.
- **Leave a lamp alone.** Lock a light and only you change it: games, schedules, the light show and *All off* pass it by.
- **Real white.** Warm white and the other whites go to the white LEDs of Hue, LIFX, WiZ, Govee, Yeelight and Nanoleaf lights (and the white channel of a Shelly RGBW) as a real color temperature, not a mix of red, green and blue. On by default; untick *Use the white LEDs of lights that have them* (Setup → Lights) for the old mixed white. See the [hardware notes](docs/HARDWARE.md).
- **On a laptop.** While the charger is out the PC's own lights can dim or switch off, and moving looks hold still, so the battery lasts longer; everything is back as it was when you plug in, and one PC light can turn amber when the battery runs low (Setup → Automatic → *On battery*).
- **Bigger text.** If the window's text is small for you, *Text and control size* (Setup → App) makes everything bigger, up to 150%, or a little smaller. Ctrl+= and Ctrl+- step through the sizes and Ctrl+0 goes back to 100%. Controls are named after what you see on them for screen readers, and Windows high contrast keeps the cover colors, scene strips and status dots visible.
- **A soft pulse when a program wants you.** A Discord, Teams or WhatsApp message, a call, a finished download: when a program flashes on the taskbar, your lights swell twice in its color, and one light can keep a soft glow until you've looked (Setup → Automatic).
- **See the doorbell.** For people who are deaf or hard of hearing: Glowstage can listen to a microphone for the doorbell, a knock, a smoke alarm, a phone ringing or a baby crying, and your lights show it, each in its own color, and each sound can have its own lights (the doorbell on the hallway lamp, the baby on the bedroom's, the smoke alarm everywhere). The sound is recognised on your PC by the same small AI the light show uses, and nothing is recorded, saved or sent (Setup → Automatic → *Doorbell and other sounds*). It doesn't replace a real smoke alarm.
- **Clap twice.** Like the old clap lamps: two quick claps switch the room's lights (or all of them, or one group) off and on again, with the microphone you chose for sound alerts (also when sound alerts are off) and the same rule: nothing recorded, saved or sent. Music from the PC, talking or a door don't count. Off until you switch it on (Setup → Automatic → *Clap twice*).
- **Lights off when you step away.** Lock the PC, let its screen go off or put it to sleep, and the PC's lights (or all of them) switch off; they come back as they were when you return (Setup → Automatic). Before that, if you like, they dim like a phone screen when you haven't touched the keyboard or mouse for a while, and glide back at the first touch (*When you're idle: dim the lights*).
- **A light that tells you what's up.** Pick a light and it turns a dim orange-red while the internet is down, so you know at a glance whether it's the game or your connection, or a soft blue while rain is expected in the next half hour, so you know whether to cycle home now or wait, or a soft amber, orange or red while the air outside is poor, so you know whether to open a window. Each is off until you switch it on (Setup → Automatic).
- **A busy light for the home office.** Pick the light by your door or on your desk (Setup → Automatic → *You're busy*) and it turns a steady red while you say you're busy, and if you like a soft green when you're free. Say it from the tray, Ctrl+K ("busy 45"), a hotkey, your phone or a Stream Deck link. A busy with a time ends by itself, and *Show busy while I'm on a call* follows your camera or microphone. Off until you pick a light.
- **Signals on your keyboard's keys.** On a keyboard Glowstage lights key by key, busy, internet down, rain on the way and a low battery can each light one key (Insert, Home, Page Up and Page Down to start with), steadily and on top of any look, even with no other light (Setup → Keyboard → *Signals on keys*, off until you switch it on).
- **Light on your PC.** The looks are built to use little CPU, also on a long strip.
- **In sync with what you hear.** Bluetooth headphones play the sound later than your PC sends it; Glowstage notices and waits for them. Slow lights (Hue, Govee, Home Assistant) get calmer looks that still catch every hit.
- **From your phone.** Scan a code in Setup and your phone controls the lights on the same Wi-Fi: every light or a whole group on and off, brightness, presets, a color or a look, the light show, the focus timer and the sleep timer, or a photo you take there and then for the room's colors. Switch sound alerts on, or tap *Find me* and every light gives a warm pulse. Undo and Redo, pause the automatic looks, and see *Last change* with the list of why your lights changed. A few lines at the top tell you what the PC's window tells you: rain on the way, the internet down, a light that keeps dropping off, a schedule due soon with *Skip the next one*. Off until you switch it on; only the phone with the code's secret link gets in. Add it to your home screen and it opens like an app (on Android, long-press its icon for All off, All on, your presets, the light show or a countdown). Stream Deck, AutoHotkey and Home Assistant can switch your lights the same way, with a link from Setup.
- **Your setup is safe.** Every day you use it, Glowstage keeps a copy of your presets, lights and settings for 14 days. Go back to one in two clicks, or save everything to a file and take it to another PC.
- **Works out of the box.** A short welcome tour finds your lights, fetches OpenRGB for the RGB inside your PC if you want it, gets you to your first light show in a minute and ends with a few things worth knowing (lights that tell you things, schedules, your phone as a remote, Home Assistant). It lives quietly in the tray, and when a light stops answering, or keeps dropping off (three times in 24 hours), Home tells you which one and what to try for that kind of light; *Check my setup* looks over everything at once.

<p align="center">
  <img src="docs/images/home.png" alt="The Home page: presets, your own groups, and every light with its own switch and brightness" width="49%">
  <img src="docs/images/presets.png" alt="The Presets page: lighting presets and presets that move to the music" width="49%">
</p>

## Supported lights

| Lights | How |
|---|---|
| Motherboards, RAM, GPUs, coolers, fans, keyboards, mice, mousepads, headsets: the 300+ devices [OpenRGB](https://openrgb.org) supports | OpenRGB's SDK server, started by Glowstage (the welcome tour can download it for you) |
| [WLED](https://kno.wled.ge) strips and matrices | Found automatically; realtime streaming at up to 50 fps |
| Nanoleaf (Shapes, Canvas, Light Panels, Lines, Elements) | Found automatically; press Pair and hold the power button. Touch actions *(beta)* for a tap, double tap or swipe on the panels, see the [hardware notes](docs/HARDWARE.md) |
| ASRock Radeon graphics cards (not supported by OpenRGB) | Directly over the card's I2C bus |
| QMK keyboards that speak SignalRGB's protocol (e.g. MCHOSE GX87), per key | Directly over USB |
| SteelSeries keyboards, mice and headsets *(beta)* | Through SteelSeries GG (GameSense) while it runs, for when GG keeps them from OpenRGB; switch it on in Setup |
| Razer keyboards, mice, headsets, mouse mats and Chroma Link *(beta)* | Through Razer Synapse (Chroma SDK) while it runs, for when Synapse keeps them from OpenRGB; switch it on in Setup |
| Philips Hue *(beta)* | Bridge found automatically; press the link button, then Pair |
| LIFX *(beta)* | Found automatically |
| Govee *(beta)* | Found automatically once LAN Control is on in the Govee Home app |
| Yeelight *(beta)* | Found automatically once LAN Control is on in the Yeelight app |
| WiZ (Philips WiZ and other WiZ bulbs, strips and lamps) *(beta)* | Found automatically once Allow local communication is on in the WiZ app |
| Elgato Key Light and Light Strip *(beta)* | Found automatically |
| Shelly color lights (Bulb RGBW, RGBW2, Plus and Pro RGBW/RGB) *(beta)* | Found automatically once Restricted login is off in the Shelly app |
| Twinkly *(beta)* | Found automatically; realtime streaming |
| Magic Home / Flux LED Wi-Fi controllers *(beta)* | Found automatically |
| Anything in Home Assistant *(beta)* | Add your Home Assistant address and a long-lived access token |
| DMX stage lights over Art-Net or sACN *(beta)* | Art-Net nodes found automatically; patch your fixtures in Setup |

Lights marked *beta* are new and haven't been tested on every model. If yours misbehaves, or isn't on the list, please [open an issue](https://github.com/BDSuspiciouS/glowstage/issues/new/choose).

## Install

1. Download `GlowstageSetup-x.y.z.exe` from the [latest release](https://github.com/BDSuspiciouS/glowstage/releases/latest) and run it. Windows asks once for permission, because Glowstage goes into Program Files and adds Glowstage Service.
2. Glowstage is in your Start menu when setup is done (and starts right away if you leave that ticked).
3. The welcome tour finds your lights. Open **Light show**, press **Start the show** and play some music.

Glowstage Service is a small Windows service that starts OpenRGB with administrator rights for Glowstage, installs its updates and starts it again if it stops unexpectedly, so you never see a permission prompt for those. To remove everything, uninstall Glowstage in Windows **Settings → Apps**; it asks whether to keep your lights, presets and settings.

Prefer a portable copy without the service? Download `Glowstage-x.y.z-windows.zip` instead, unzip it anywhere (your Documents is fine) and run `Glowstage.exe`. It adds itself to the Start menu.

Windows 10 or 11, 64-bit. Windows may say the app is from an unknown publisher, because it isn't code-signed (that costs money every year): choose *More info → Run anyway*. When a new version is out, Glowstage tells you and updates itself with one click: it gets the new version from this page, checks its signature against the maker's key built into Glowstage (so nobody else can slip in an update, even with the GitHub account) and the checksum, and restarts. Or let it install updates by themselves (Setup → App, *New versions*: *Install by themselves*): a new version is then downloaded and checked in the background, and goes in when you quit Glowstage or while your PC sits unused.

## Support Glowstage

Glowstage is free, has no ads and collects nothing about you. It's made by one person, in spare time. If it brings your room to life, a donation keeps it going: support for more lights, better light shows, fixes.

<p>
  <a href="https://github.com/sponsors/BDSuspiciouS"><img alt="Sponsor on GitHub" src="https://img.shields.io/badge/Sponsor%20on%20GitHub-%E2%9D%A4-ff7aa8?style=for-the-badge"></a>
</p>

Free ways to help: give the project a ⭐, tell a friend, or [report a bug or an idea](https://github.com/BDSuspiciouS/glowstage/issues/new/choose). Thank you.

## Questions

<details>
<summary><b>The lights run a little ahead of (or behind) the music</b></summary>

Open **Light show**, open **Sync** under Settings and move the slider. Bluetooth headphones and speakers are detected and get about 0.2 s on their own; Remote Desktop and some speakers need a nudge. The setting is remembered per sound output.
</details>

<details>
<summary><b>The light show doesn't react</b></summary>

Glowstage listens to the sound your PC plays on its default output (no microphone, unless you chose one on the Light show page). Check that the music plays on that output, and that the player itself isn't muted. A player turned far down still works.
</details>

<details>
<summary><b>My PC's RGB doesn't show up</b></summary>

The RGB inside your PC goes through OpenRGB. Setup → PC lighting can download it and start it for you; some motherboards and RAM only show up when OpenRGB runs as administrator (a switch in the same place). Windows asks once: Glowstage then copies OpenRGB into *Program Files\Glowstage OpenRGB*, where other programs can't change it, and starts that copy without asking again. Remove that folder with administrator rights if you stop using Glowstage. See the [hardware notes](docs/HARDWARE.md).
</details>

<details>
<summary><b>Glowstage froze or closed</b></summary>

It writes down where it was in `%APPDATA%\Glowstage\hang.log` (when it stops responding) and `crash.log`. Please attach those and `glowstage.log` to a [bug report](https://github.com/BDSuspiciouS/glowstage/issues/new/choose).
</details>

<details>
<summary><b>Is the Counter-Strike 2 lighting safe for VAC?</b></summary>

Yes. It uses Valve's own game state integration, the feature RGB makers and stream overlays use: CS2 itself sends what happens in the match to Glowstage on your PC. Nothing reads the game's memory or changes the game. Connecting puts one small text file (`gamestate_integration_glowstage.cfg`) in CS2's cfg folder; Disconnect removes it. Dota 2 works the same way, with its own file in Dota's cfg folder; Dota also needs `-gamestateintegration` in its launch options in Steam.
</details>

<details>
<summary><b>And the League of Legends lighting?</b></summary>

It asks the Live Client Data API, which League of Legends itself offers on your PC (127.0.0.1) while a match runs: the same data in-game overlays use. Nothing reads the game's memory, changes its files or sends anything to the game. It's off until you switch it on in Setup → Games.
</details>

<details>
<summary><b>Does Glowstage use my camera or microphone?</b></summary>

Not unless you ask it to. The light show listens to the sound your PC plays, not a microphone, and with *From the album cover* or *Album colors* it only reads the title and cover that Windows' media flyout already shows.

Three things can listen to a microphone, each off until you switch it on, and only while it's on: *A microphone* on the Light show page (for a record player or a party), *Doorbell and other sounds* and *Clap twice* (both in Setup → Automatic). Sound alerts and clapping use the same microphone, which you choose once and which is opened only once. The sound is analyzed on your PC as it comes in and thrown away: nothing is recorded, saved or sent, and Windows shows its microphone icon meanwhile. Clapping needs no AI, it only measures how loud and sharp the sound is; sound alerts use the same small AI as the light show.

*On a call* and *Show busy while I'm on a call* (off until you switch them on) only read whether Windows says an app is using your camera or microphone, the same thing the privacy icon in your taskbar shows. They never see or hear what they pick up. *Mute the microphone* only switches the Windows mute.
</details>

<details>
<summary><b>What does Glowstage send over the internet?</b></summary>

Your lights are controlled on your own network, and Glowstage collects nothing about you. It reaches the internet in only a few places:

- **GitHub**, once a day: whether there's a new version and where people can support the project (two public files; nothing about you is sent; to switch it off, choose *Only when I check* under *New versions* in Setup → App). A new version is only downloaded when you click *Update now*, or by itself if you chose *Install by themselves*.
- **Open-Meteo**, only while it's needed: the *Weather outside* look asks for the weather every 15 minutes while a light shows it, *Rain is on the way* asks for the rain every 10 minutes, and *The air outside is poor* asks for the air quality every 30 minutes, while they're switched on and a light is chosen. They send only your rough location (the middle of your country from Windows' region setting, or the town you picked, rounded to about a kilometer). Looking up a town sends the name you typed.
- **The makers of OpenRGB and the enhanced genre AI**, only when you ask for them.

Nothing else: no account, no analytics. The signals, the album colors and the busy light are worked out on your PC.

On your own network, Glowstage talks to your lights and bridges (a Hue bridge too, for *Import Hue scenes*, never the Hue cloud, and a Nanoleaf's own touch events when you switch on its touch actions). If you switch on the **phone remote**, Glowstage listens on your Wi-Fi, and only a phone with the secret link gets in. If you switch on **Home Assistant (MQTT)**, it connects to the broker you named, with the username and password you gave (TLS if you choose it).
</details>

## For developers

```
python -m pip install -r requirements.txt
python -m glowstage
```

Python 3.12. `tools\build.ps1` builds `Glowstage.exe` and the release zip on your own PC. To work on the interface in a browser with sample lights, serve `glowstage/ui` (`python -m http.server --directory glowstage/ui`) and open it. `tools/show_bench.py` replays recorded songs through the light show and measures how it does, see [the light show in detail](docs/LIGHT-SHOW.md). `tools/window_check.py` checks the real app window (start it with `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9333`): JavaScript errors while it loads, and whether Home, the effects and Setup show up with your real data.

## License

Glowstage is licensed under the [GNU General Public License v3.0](LICENSE). It uses OpenRGB (GPL-2.0) as a separate program, and the YAMNet model (Apache-2.0) with AudioSet labels (CC BY 4.0) by Google. The enhanced genre AI, Discogs-EffNet by the Music Technology Group (Universitat Pompeu Fabra), is not part of Glowstage: when you ask for it, Glowstage downloads it from its makers, under its own license (CC BY-NC-SA 4.0, non-commercial use).
