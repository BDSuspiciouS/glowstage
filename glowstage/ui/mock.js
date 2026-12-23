"use strict";
/* Sample backend so the UI can be previewed in a plain browser. Not used by the app.
   Flags go in the address (?offline&groups): offline, locked, groups, update, asking, port, ... Each is explained where it is used below.
   The internet watch (a light that warns when the PC has no internet): ?netwatch it is on with the Desk strip, ?netwatch=down the internet is down
   (the light shows the warning), ?netwatch=unknown Windows can't tell.
   The rain watch (a light that turns blue when rain is on the way): ?rain it is on with the Desk strip and rain is expected (the light is blue),
   ?rain=now it is raining, ?rain=dry the forecast is dry, ?rain=unknown the forecast can't be had.
   The air watch (a light that takes a soft color while the air outside is poor): ?air it is on with the Desk strip and the air is poor (AQI 64, orange),
   ?air=good the air is good (AQI 18), ?air=unknown the air quality can't be had.
   The busy light (one light that is red while you say you're busy): ?busy it is on with the Desk strip and you are busy until half an hour from now (the
   light is red), ?busy=call you are busy because you're on a call, ?busy=free you said you're free (soft green), ?busy=off the light is chosen and nothing is said.
   Calmer light show at night: ?nightshow quiet hours are on and inside their hours: the Light show page says "Calmer now: quiet hours until 07:00"; without it quiet hours are off.
   Coming up (Home): ?upcoming four sample rows (a schedule's next time is skipped, the others can be skipped), ?upcoming=none nothing planned (the empty state);
   without it the list is worked out from the sample schedules, the night limit (?night) and the sleep timer (?sleep).
   Glowstage Service (Setup → App, under Updates): ?service the setup installed this app and the service runs, ?service=stopped it is installed but not running, ?service=stuck it runs but does not answer, ?service=partial two lights weren't found at the last boot;
   without it this is the zip version and the page says nothing about a service.
   Touch actions of a Nanoleaf (Setup → Lights): ?nanotouch the Shapes has them on (double tap, swipes); without it they are off.
   The countdown (a kitchen timer in light): ?countdown two that run (Tea and Pizza), ?countdownring one that rings and one that runs.
   The first start and the empty states:
     ?fresh       a first start: no lights found yet, no groups, schedules or looks per program, OpenRGB not installed, the welcome tour not done
     ?nolights    a search that found no lights at all (OpenRGB runs and has nothing to light)
     ?alloffline  every light has stopped answering
     ?drops       the Desk strip has dropped off 7 times today: Home's quiet note, and a row in Check my setup (?check opens it; ?check=fine opens it with nothing to look at)
     ?nopresets   every preset deleted
     ?gone        two times in Schedule use a preset and a group that were removed (Setup has the orange dot)
   Import Hue scenes (Presets page): ?huescenes the Hue bridge is paired and has six scenes (one with lights Glowstage doesn't have, one whose name is taken),
   ?huescenes=none it has no scenes, ?huescenes=down it doesn't answer. Without it the bridge is not paired. */
(() => {
  const RESTARTED = (location.search.match(/[?&]restarted=(frozen|crash)(?=&|$)/) || [])[1] || "";   // ?restarted=frozen or ?restarted=crash: Home says Glowstage started again by itself
  const OFFLINE = /[?&]offline\b/.test(location.search);   // ?offline: two lights stop answering
  const NIGHTSHOW = /[?&]nightshow\b/.test(location.search);   // ?nightshow: quiet hours are on and it is inside them: the light show is calmer ("Calmer now: quiet hours until 07:00")
  const NANOTOUCH =/[?&]nanotouch\b/.test(location.search);   // ?nanotouch: the Nanoleaf has its touch actions on (a double tap, swipes)
  const HUE = (location.search.match(/[?&]huescenes=(none|down)(?=&|$)/) || [])[1] || (/[?&]huescenes(&|$)/.test(location.search) ? "yes" : "");   // ?huescenes: a paired Hue bridge with scenes
  const mockDay = ahead => {      // the day `ahead` days from today as 2026-12-24 (a "once" schedule that is still to come, or that has run)
    const d = new Date(Date.now() + ahead * 864e5);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  };
  const st = (o = {}) => ({ on: true, brightness: 100, mode: "color", color: "#7c4dff", color2: "#00e5ff",
    effect: "rainbow", speed: 50, native: null, palette: null, my_colors: [], pulse: 0, paint: {}, paint_base: "#505050", ...o });
  const effects = [["rainbow", "Rainbow wave", ["speed", "palette"]], ["spectrum", "Spectrum cycle", ["speed", "palette"]],
    ["breathing", "Breathing", ["speed", "color", "color2", "palette"]], ["wave", "Color wave", ["speed", "color", "color2", "palette"]],
    ["gradient", "Gradient", ["color", "color2", "palette"]],
    ["comet", "Comet", ["speed", "color", "color2", "palette"]], ["twinkle", "Starlight", ["speed", "color", "color2", "palette"]],
    ["fire", "Fire", ["speed"]], ["aurora", "Aurora", ["speed"]], ["candle", "Candle", ["speed"]], ["ocean", "Ocean", ["speed"]],
    ["lava", "Lava lamp", ["speed"]], ["storm", "Thunderstorm", ["speed"]],
    ["snow", "Snowfall", ["speed"]], ["string_lights", "Holiday lights", ["speed", "palette"]], ["candy_cane", "Candy cane", ["speed", "color", "color2", "palette"]], ["fireworks", "Fireworks", ["speed", "palette"]], ["fireflies", "Fireflies", ["speed"]], ["rain", "Rain", ["speed"]], ["matrix", "Matrix", ["speed", "palette"]], ["starfield", "Starfield", ["speed", "palette"]], ["disco_ball", "Disco ball", ["speed", "palette"]], ["plasma", "Plasma", ["speed", "color", "color2", "palette"]], ["sunset", "Sunset", ["speed"]], ["typing", "Typing ripples", ["speed", "color", "color2"]], ["key_heat", "Key heat", ["speed", "palette"]], ["my_keyboard", "My keyboard", []], ["pc_load", "PC load", ["color", "color2"]], ["daylight", "Follow the sun", []], ["weather", "Weather outside", []], ["app_color", "The app you're in", []], ["album_colors", "Album colors", ["speed"]], ["follow", "Same as another light", []], ["windows_accent", "Windows accent color", []], ["screen", "Screen sync", []], ["screen_sound", "Screen + sound", []],
    ["music_show", "Light show", ["speed"], "music"],
    ["music_party", "Party", ["speed"], "music"], ["music_ripple", "Bass ripple", ["speed"], "music"],
    ["music_spectrum", "Spectrum", ["speed"], "music"], ["music_pulse", "Beat pulse", ["speed", "color", "color2"], "music"],
    ["music_vu", "VU meter", ["speed", "color", "color2"], "music"], ["music_romantic", "Romantic", ["speed", "color", "color2"], "music"],
    ["music_organ", "Color organ", ["speed"], "music"], ["music_bloom", "Center bloom", ["speed", "color", "color2"], "music"],
    ["music_sparkle", "Sparkle", ["speed"], "music"], ["music_meteor", "Meteor", ["speed"], "music"],
    ["music_fire", "Music fire", ["speed"], "music"], ["music_aurora", "Northern lights", ["speed"], "music"],
    ["music_heart", "Heartbeat", ["speed", "color", "color2"], "music"]]
    .map(([id, name, uses, group]) => ({ id, name, uses, group: group || "animation",
      flows: ["rainbow", "spectrum", "breathing", "wave", "gradient", "comet", "aurora", "ocean", "lava", "storm", "snow", "string_lights", "candy_cane", "fireworks", "fireflies", "rain", "matrix", "starfield", "disco_ball", "plasma", "sunset", "pc_load", "weather", "album_colors"].includes(id) }));
  // the keys of the MCHOSE GX87, as the app tells them (paintkeys.py): [pixel, label, x, y, width], in key widths
  const gx87Keys = [[0,"Esc",0.0,0.2,1.0],[7,"F1",1.211,0.2,1.0],[12,"F2",2.27,0.2,1.0],[18,"F3",3.248,0.2,1.0],[23,"F4",4.225,0.2,1.0],[29,"F5",5.529,0.2,1.0],[35,"F6",6.507,0.2,1.0],[40,"F7",7.484,0.2,1.0],[45,"F8",8.462,0.2,1.0],[51,"F9",9.766,0.2,1.0],[57,"F10",10.743,0.2,1.0],[63,"F11",11.721,0.2,1.0],[68,"F12",12.78,0.2,1.0],[74,"Extra light 1",14.002,0.2,1.0],[76,"Print Screen",15.224,0.2,1.0],[81,"Scroll Lock",16.283,0.2,1.0],[87,"Pause",17.261,0.2,1.0],[1,"`",0.0,1.7,1.0],[6,"1",0.967,1.7,1.0],[11,"2",2.026,1.7,1.0],[17,"3",3.003,1.7,1.0],[22,"4",3.981,1.7,1.0],[27,"5",5.04,1.7,1.0],[32,"6",6.018,1.7,1.0],[38,"7",6.996,1.7,1.0],[43,"8",7.973,1.7,1.0],[48,"9",9.032,1.7,1.0],[53,"0",10.01,1.7,1.0],[59,"-",10.988,1.7,1.0],[65,"=",11.965,1.7,1.0],[71,"Backspace",13.013,1.7,2.0],[77,"Insert",15.224,1.7,1.0],[82,"Home",16.283,1.7,1.0],[88,"Page Up",17.261,1.7,1.0],[3,"Tab",0.0,2.7,1.5],[9,"Q",1.537,2.7,1.0],[14,"W",2.515,2.7,1.0],[20,"E",3.492,2.7,1.0],[25,"R",4.47,2.7,1.0],[30,"T",5.529,2.7,1.0],[36,"Y",6.507,2.7,1.0],[41,"U",7.484,2.7,1.0],[46,"I",8.462,2.7,1.0],[50,"O",9.521,2.7,1.0],[56,"P",10.499,2.7,1.0],[62,"[",11.477,2.7,1.0],[66,"]",12.536,2.7,1.0],[72,"\\",13.508,2.7,1.5],[78,"Delete",15.224,2.7,1.0],[83,"End",16.283,2.7,1.0],[89,"Page Down",17.261,2.7,1.0],[4,"Caps Lock",0.021,3.7,1.75],[10,"A",1.781,3.7,1.0],[16,"S",2.759,3.7,1.0],[21,"D",3.737,3.7,1.0],[26,"F",4.714,3.7,1.0],[31,"G",5.773,3.7,1.0],[37,"H",6.751,3.7,1.0],[42,"J",7.729,3.7,1.0],[47,"K",8.788,3.7,1.0],[52,"L",9.766,3.7,1.0],[58,";",10.743,3.7,1.0],[64,"'",11.721,3.7,1.0],[70,"Enter",12.725,3.7,2.25],[75,"Extra light 2",14.247,3.7,1.0],[79,"Extra light 3",15.224,3.7,1.0],[84,"Extra light 4",16.283,3.7,1.0],[90,"Extra light 5",17.261,3.7,1.0],[5,"Left Shift",0.016,4.7,2.25],[13,"Z",2.27,4.7,1.0],[19,"X",3.248,4.7,1.0],[24,"C",4.225,4.7,1.0],[28,"V",5.285,4.7,1.0],[33,"B",6.262,4.7,1.0],[39,"N",7.24,4.7,1.0],[44,"M",8.218,4.7,1.0],[49,",",9.277,4.7,1.0],[55,".",10.254,4.7,1.0],[60,"/",11.232,4.7,1.0],[69,"Right Shift",12.231,4.7,2.75],[85,"Up",16.283,4.7,1.0],[2,"Left Ctrl",0.027,5.7,1.25],[8,"Left Win",1.249,5.7,1.25],[15,"Left Alt",2.471,5.7,1.25],[34,"Space",3.719,5.7,6.25],[54,"Right Alt",9.967,5.7,1.25],[61,"Right Win",11.27,5.7,1.25],[67,"Menu",12.492,5.7,1.25],[73,"Right Ctrl",13.714,5.7,1.25],[80,"Left",15.224,5.7,1.0],[86,"Down",16.283,5.7,1.0],[91,"Right",17.261,5.7,1.0]];
  const paintKeys = () => {
    const keys = gx87Keys.map(([pixel, label, x, y, w]) => ({ pixel, label, x, y, w, h: 1 }));
    const pick = test => keys.filter(k => test(k.label)).map(k => k.pixel);
    const groups = [["letters", "Letters", l => /^[A-Z]$/.test(l)], ["numbers", "Numbers", l => /^[0-9]$/.test(l)],
      ["fkeys", "F-keys", l => /^F\d+$/.test(l)], ["wasd", "WASD", l => "WASD".includes(l) && l.length === 1],
      ["arrows", "Arrows", l => ["Up", "Down", "Left", "Right"].includes(l)],
      ["modifiers", "Modifiers", l => /Shift|Ctrl|Alt|Win|Caps Lock|Tab/.test(l)]]
      .map(([id, name, test]) => ({ id, name, pixels: pick(test) }));
    return { keys, groups, width: 18.26, height: 6.7 };
  };
  const zones = [{ index: 0, name: "Pump", leds: 29, min: 29, max: 29, resizable: false, detected: -1 },
    ...[1, 2, 3, 4, 5, 6].map(i => ({ index: i, name: `Corsair Fan Header ${i}`, leds: i <= 3 ? 8 : 0, min: 0, max: 34,
      resizable: true, detected: i <= 3 ? 8 : null }))];
  const fakeMics = [{ id: "mic-usb", name: "Microphone (USB Audio)", default: false },
    { id: "mic-array", name: "Microphone Array (Realtek(R) Audio)", default: true }];
  // ?mic starts on the default microphone, ?mic=usb on the USB one, and &missing makes it one that isn't there
  const micAsked = (location.search.match(/[?&]mic=usb(?=&|$)/) ? "usb" : /[?&]mic(&|$)/.test(location.search) ? "default" : "");
  // ?app starts on one program (Spotify), ?app=discord on one that isn't running; ?noapps is a Windows without it
  const fakeApps = [{ exe: "spotify.exe", name: "Spotify", playing: true }, { exe: "chrome.exe", name: "Google Chrome", playing: true },
    { exe: "discord.exe", name: "Discord", playing: false }];
  const appAsked = /[?&]app=discord(?=&|$)/.test(location.search) ? "discord.exe" : /[?&]app(&|$)/.test(location.search) ? "spotify.exe" : "";
  const appsOk = !/[?&]noapps\b/.test(location.search);
  const appAudio = exe => {
    const found = fakeApps.find(a => a.exe === exe), name = found ? found.name : exe.replace(/\.exe$/, "");
    return { device: "Headphones (WH-1000XM4)", listening: false, kind: "bluetooth", source: `app:${exe}`, missing: false, appsOk,
      app: { exe, name, state: exe === "discord.exe" ? "not_running" : "listening" }, sync: { ms: 200, auto: true } };
  };
  const GONE = /[?&]gone\b/.test(location.search);   // ?gone: two times in Schedule use a preset and a group that were removed
  // ?groups: two of your own groups to start with (Setup → Lights → Your groups; Home; the phone)
  const groupDefs = /[?&]groups\b/.test(location.search)
    ? [{ name: "Desk", ids: ["wled:1", "wled:2", "qmk:gx87"] }, { name: "Evening", ids: ["wled:1", "nanoleaf:1", "hue:001788:3", "gone:lamp"] }] : [];
  const data = {
    revision: 1,
    showExcluded: [],
    locked: /[?&]locked\b/.test(location.search) ? ["wiz:a8bb50123456"] : [],   // ?locked: the bedside lamp is left alone
    appLooks: [{ exe: "photoshop.exe", name: "Adobe Photoshop 2025", action: "preset:Focus" }],
    // (the first one has its next time skipped: "skip" is the day it is due, "Skips 23:00 tomorrow" in its row)
    schedules: [{ time: "23:00", days: [0, 1, 2, 3, 4, 5, 6], action: "preset:Late night", enabled: true, skip: mockDay(1) },
      { time: "sunset", offset: -30, days: [0, 1, 2, 3, 4, 5, 6], action: "preset:Focus", enabled: true },
      // a preset that arrives slowly ("over": 5, 15, 30 or 60 minutes), and a wake-up that ends on a preset ("then"; one that is gone says "(preset removed)")
      { time: "21:30", days: [0, 1, 2, 3, 4, 5, 6], action: "preset:Late night", over: 30, enabled: true },
      { time: "07:00", days: [0, 1, 2, 3, 4], action: "wake:30", then: "Focus", enabled: true },
      { time: "09:00", days: [5, 6], action: "wake:15", then: "Old sunrise", enabled: true },
      { time: "01:00", days: [0, 1, 2, 3, 6], action: "off", enabled: true },
      // a leeway: up to 5, 15, 30 or 60 minutes later, a minute picked each day (the server says today's time, scheduleToday below)
      { time: "22:00", days: [0, 1, 2, 3, 4, 5, 6], action: "on", lights: "room", leeway: 15, enabled: true },
      // a fade off (the sleep timer, started by a schedule) and on or off for some lights: "pc", "room" or "group:<name>" (?gone: one shows "(group removed)")
      { time: "23:30", days: [0, 1, 2, 3, 4, 5, 6], action: "sleep:30", enabled: true },
      { time: "23:45", days: [4, 5], action: "off", lights: "room", enabled: true },
      { time: "07:30", days: [0, 1, 2, 3, 4], action: "on", lights: "group:Desk", enabled: true },
      ...(GONE ? [{ time: "19:15", days: [0, 1, 2, 3, 4, 5, 6], action: "preset:Old evening", enabled: true }] : []),
      // for a date: "03-14" every year, "2026-12-24" once (and "ran" once it has)
      { time: "08:00", days: [0, 1, 2, 3, 4, 5, 6], date: "03-14", action: "preset:Focus", enabled: true },
      { time: "sunset", offset: 0, days: [0, 1, 2, 3, 4, 5, 6], date: mockDay(10), action: "preset:Late night", enabled: true },
      { time: "20:00", days: [0, 1, 2, 3, 4, 5, 6], date: mockDay(-20), ran: mockDay(-20), action: "on", enabled: true }],
    get scheduleToday() { return this.schedules.map(s => s.leeway && /^\d\d:\d\d$/.test(s.time) ? "Today at " + s.time.slice(0, 3) + String(7 % (s.leeway + 1) + 5).padStart(2, "0") : ""); },      // (the real app picks the minute with a hash)
    hotkeysTaken: [],
    update: /[?&]update\b/.test(location.search)
      ? { version: "0.9.19", url: "https://github.com/BDSuspiciouS/glowstage/releases/tag/v0.9.19" } : null,
    askSupport: /[?&]support\b/.test(location.search),
    offlineAge: OFFLINE ? 120 : 0,   // with ?offline the lights count as already gone for two minutes
    activePreset: "",
    devices: [
      { id: "openrgb:Corsair Commander Core", kind: "openrgb", group: "pc", name: "Commander Core", online: true, error: null,
        pixels: 131, hasNative: false, label: "Cooler · 131 LEDs", deviceType: "COOLER", zones, state: st({ mode: "effect", effect: "music_show", speed: 70 }), hidden: false },
      { id: "openrgb:QCK", kind: "openrgb", group: "pc", name: "QCK Prism XL", online: true, error: null, pixels: 2,
        hasNative: false, label: "Mousemat · 2 LEDs", deviceType: "MOUSEMAT", zones: [], state: st({ color: "#ff0090" }), hidden: false },
      { id: "asrock_gpu:0", kind: "asrock_gpu", group: "pc", name: "Graphics card", online: true, error: null, pixels: 12,
        hasNative: false, label: "ASRock · 12 LEDs", state: st({ mode: "effect", effect: "music_show", speed: 70 }), hidden: false },
      { id: "qmk:gx87", kind: "qmk", group: "pc", name: "Keyboard", online: true, error: null, pixels: 92, keys: !/[?&]nokeys/.test(location.search),
        hasNative: false, label: "GX87 · 87 keys", state: st({ mode: "effect", effect: "music_show", speed: 70 }), hidden: false },
      { id: "wled:1", kind: "wled", group: "room", name: "Desk strip", online: true, error: null, pixels: 297, hasNative: true,
        label: "WLED 0.15.3", host: "192.168.1.26", state: st({ mode: "effect", effect: "music_show", speed: 70 }), hidden: false },
      { id: "wled:2", kind: "wled", group: "room", name: "Monitor", online: !OFFLINE, error: OFFLINE ? "Not responding" : null, pixels: 99, hasNative: true,
        label: "WLED 0.15.3", host: "192.168.1.27", state: st({ mode: "effect", effect: "music_show", speed: 70 }), hidden: false },
      { id: "nanoleaf:1", kind: "nanoleaf", group: "room", name: "Shapes", online: !OFFLINE, error: OFFLINE ? "Unreachable" : null, pixels: 9,
        hasNative: true, label: "Nanoleaf Shapes · 9 panels", host: "192.168.1.30", paired: true, state: st({ mode: "effect", effect: "music_show", speed: 70 }), hidden: false,
        touch: { on: NANOTOUCH, listening: NANOTOUCH && !OFFLINE, actions: NANOTOUCH ? { tap: "none", double: "lights", up: "brighter", down: "darker", left: "next_preset", right: "preset:Warm white" } : { tap: "none", double: "lights", up: "none", down: "none", left: "none", right: "none" } } },
      { id: "hue:001788:3", kind: "hue", group: "room", name: "Floor lamp", online: false, error: "Not paired", pixels: 1,
        hasNative: false, label: "Hue color lamp", host: "192.168.1.41", paired: false, state: st({ color: "#ffb46b" }), hidden: false },
      { id: "wiz:a8bb50123456", kind: "wiz", group: "room", name: "Bedside lamp", online: true, error: null, pixels: 1,
        hasNative: true, label: "WiZ · color", host: "192.168.1.52", state: st({ color: "#ffb46b" }), hidden: false },
    ],
    hubs: [{ id: "hue:001788", kind: "hue", name: "Hue bridge", host: "192.168.1.41", online: !!HUE, error: HUE ? null : "Not paired", paired: !!HUE, lights: 1 },
      { id: "dmx:artnet-0", kind: "dmx", name: "Art-Net universe 0", host: "", online: true, error: null, paired: true, lights: 2,
        protocol: "artnet", universe: 0, layouts: ["RGB", "GRB", "RGBW", "DRGB", "DRGBW"],
        fixtures: [{ id: "f1", name: "Par left", start: 1, pixels: 1, layout: "DRGB" }, { id: "f2", name: "Par right", start: 5, pixels: 1, layout: "DRGB" }] }],
    drivers: [["wled", "WLED"], ["nanoleaf", "Nanoleaf", "Hold the controller's power button for 5-7 seconds until the lights flash, then press Pair within 30 seconds."],
      ["hue", "Philips Hue", "Press the round link button on the Hue bridge, then press Pair within 30 seconds.", true],
      ["govee", "Govee", "Turn on LAN Control for the light in the Govee Home app (device settings → LAN Control).", true],
      ["lifx", "LIFX", "", true], ["yeelight", "Yeelight", "Turn on LAN Control for the light in the Yeelight app.", true],
      ["wiz", "WiZ", "Found automatically once Allow local communication is on in the WiZ app", true],
      ["shelly", "Shelly", "Found automatically once Restricted login is off in the Shelly app", true],
      ["elgato", "Elgato", "", true], ["twinkly", "Twinkly", "", true], ["magichome", "Magic Home", "", true]]
      .map(([kind, title, pairing, beta]) => ({ kind, title, hub: kind === "hue", pairing: pairing || "", beta: !!beta,
        fields: [{ key: "host", label: "IP address", placeholder: "192.168.1.40" }] }))
      .concat([{ kind: "homeassistant", title: "Home Assistant", hub: true, beta: true,
        pairing: "Create a long-lived access token in Home Assistant (your profile → Security → Long-lived access tokens) and add it here.",
        fields: [{ key: "url", label: "Home Assistant address", placeholder: "http://homeassistant.local:8123" },
          { key: "token", label: "Long-lived access token", placeholder: "From your Home Assistant profile → Security", secret: true }] },
        { kind: "dmx", title: "DMX (Art-Net / sACN)", hub: true, beta: true, pairing: "",
          fields: [{ key: "protocol", label: "Protocol", options: ["artnet", "sacn"], placeholder: "artnet" },
            { key: "host", label: "Node IP address (empty = broadcast / multicast)", placeholder: "192.168.1.60" },
            { key: "universe", label: "Universe", placeholder: "0" }] }]),
    stage: {
      "wled:1": { start: 0, end: 0.68, layer: "front", custom: false }, "wled:2": { start: 0.12, end: 0.6, layer: "front", custom: false },
      "qmk:gx87": { start: 0.22, end: 0.52, layer: "front", custom: false },
      "asrock_gpu:0": { start: 0.72, end: 0.82, layer: "front", custom: false },
      "openrgb:Corsair Commander Core": { start: 0.82, end: 0.91, layer: "front", custom: false },
      "openrgb:QCK": { start: 0.91, end: 1, layer: "front", custom: false },
      "nanoleaf:1": { start: 0, end: 1, layer: "back", custom: false }, "hue:001788:3": { start: 0, end: 1, layer: "back", custom: false },
    },
    about: { name: "Glowstage", version: "0.9.18", repo: "https://github.com/example/glowstage",
      donate: [{ name: "GitHub Sponsors", url: "https://github.com/sponsors/example" }, { name: "Card or iDEAL", url: "https://buy.stripe.com/example" }, { name: "PayPal", url: "https://paypal.me/example" }],
      commandLine: { prefix: "\"C:\\Program Files\\Glowstage\\Glowstage.exe\"", rows: [
        { args: "--on", text: "Switch the lights on" }, { args: "--off", text: "Switch the lights off" },
        { args: "--toggle", text: "Off when any light is on, on when none is" }, { args: "--preset \"Movie night\"", text: "Apply a preset" },
        { args: "--brightness 40", text: "Brightness from 0 to 100, for the lights that are on" },
        { args: "--color \"#ffb46b\"", text: "A plain color on the lights" }, { args: "--effect \"Aurora\"", text: "A look, by its name" },
        { args: "--group room --off", text: "Only the lights of pc, room or one of your groups" },
        { args: "--flash \"#00e05a\" --times 3", text: "A soft pulse in a color, then your lights go on as they were: a doorbell, a finished download (1 to 5 times)" },
        { args: "--next-preset", text: "The next preset in your list" }, { args: "--brighter", text: "Brighter by 10 %, for the lights that are on" },
        { args: "--dimmer", text: "Dimmer by 10 %, for the lights that are on" }, { args: "--show toggle", text: "The light show: on, off or toggle" },
        { args: "--busy 30", text: "The busy light, for 30 minutes (1 to 480), or until --free without a number" },
        { args: "--free", text: "The busy light goes out" }, { args: "--countdown 10 \"Tea\"", text: "A countdown in light, from 1 to 180 minutes, with a label if you like" },
        { args: "--sleep 30", text: "The sleep timer: fade out and switch off in 30 minutes (1 to 240), or --sleep cancel" },
        { args: "--focus start", text: "Start or stop the focus timer (--focus stop)" },
        { args: "--pause 60", text: "Pause the automatic looks for 60 or 180 minutes, or until tomorrow (--pause tomorrow)" },
        { args: "--resume", text: "Let the automatic looks work again" }] } },
    openrgb: { ...(/[?&]asking/.test(location.search)
        ? { status: "asking", message: "Windows asks whether OpenRGB may start as administrator. Choose Yes on that prompt: if you don't see it, it waits behind a blinking shield on the taskbar." }
        : { status: "connected", message: "Connected · 2 devices" }),
      path: "C:\\Program Files\\Glowstage\\tools\\OpenRGB\\OpenRGB.exe",
      bundled: true, elevated: false, pawnio: true, autoLaunch: true, install: { state: "idle", progress: 0, message: "", version: "1.1" },
      port: /[?&]port/.test(location.search) ? 6743 : 6742,
      portNote: /[?&]port/.test(location.search) ? "Windows keeps port 6742 for itself since it started, so OpenRGB uses port 6743 for now." : "" },
    razer: { on: /[?&]razer/.test(location.search), types: ["keyboard", "mouse", "mousepad"], status: "off", text: "", lights: 0,
      kinds: [{ id: "keyboard", name: "Razer keyboard" }, { id: "mouse", name: "Razer mouse" }, { id: "headset", name: "Razer headset" },
        { id: "mousepad", name: "Razer mouse mat" }, { id: "keypad", name: "Razer keypad" }, { id: "chromalink", name: "Razer Chroma Link" }] },
    steelseries: { on: /[?&]steelseries/.test(location.search), types: ["keyboard", "mouse"], status: "off", message: "",
      available: [{ id: "keyboard", title: "SteelSeries keyboard (per key)" }, { id: "mouse", title: "SteelSeries mouse" }, { id: "headset", title: "SteelSeries headset" }] },
    genreAi: { state: "idle", progress: 0, message: "", name: "Discogs-EffNet", maker: "Music Technology Group, Universitat Pompeu Fabra",
      license: "CC BY-NC-SA 4.0", licenseUrl: "https://creativecommons.org/licenses/by-nc-sa/4.0/",
      aboutUrl: "https://essentia.upf.edu/models.html", mb: 18, installed: false, active: "YAMNet" },
    touchChoices: [["none", "Nothing"], ["next_preset", "Next preset"], ["lights", "All lights on or off"], ["show", "Light show on or off"], ["brighter", "Brighter by 10%"], ["darker", "Darker by 10%"], ["busy", "I'm busy or I'm free"], ["countdown", "Start a 10-minute countdown"]],
    // ("yours": a preset you made or changed; the Presets page lists those first)
    presets: [{ name: "Rainbow", effects: ["rainbow"], colors: [] }, { name: "Warm white", effects: [], colors: ["#ffb46b"] },
      { name: "Follow the sun", effects: ["daylight"], colors: [], split: true },
      { name: "Focus", effects: [], colors: ["#eaf1ff"], split: true },
      { name: "Desk only", effects: [], colors: ["#fff1de"], lights: 3, ids: ["asrock_gpu:0", "qmk:gx87", "wled:1"], yours: true },
      { name: "Reading", effects: [], colors: ["#ffdcb0", "#ffb46b"], split: true },
      { name: "Cozy", effects: ["breathing"], colors: ["#ff8f3f", "#ff6a1a"], split: true },
      { name: "Gaming", effects: ["rainbow", "wave"], colors: ["#3a00ff", "#00d0ff"], split: true },
      { name: "Chill", effects: ["wave"], colors: ["#5b2bff", "#00b8ff"] },
      { name: "Cyberpunk", effects: ["wave"], colors: ["#ff0090", "#00f0ff"] }, { name: "Movie", effects: ["screen"], colors: [] },
      { name: "Late night", effects: ["wave"], colors: ["#2a3cff", "#8a2cff"] },
      { name: "Festival", effects: ["music_show"], colors: [] },
      { name: "Party", effects: ["music_party"], colors: [] }, { name: "Romantic", effects: ["music_romantic"], colors: ["#1428ff", "#6a0dc8"] },
      { name: "Chill beats", effects: ["music_party"], colors: [] }, { name: "Club", effects: ["music_ripple"], colors: [] },
      { name: "Rave", effects: ["music_party"], colors: [] }, { name: "Neon pulse", effects: ["music_pulse"], colors: ["#ff1493", "#00e5ff"] },
      { name: "Inferno", effects: ["music_pulse"], colors: ["#ff2200", "#ff9500"] }, { name: "Equalizer", effects: ["music_pulse"], colors: ["#6a0dc8", "#1428ff"] },
      { name: "Ocean", effects: ["music_romantic"], colors: ["#0038ff", "#00c2c7"] }, { name: "Sunset", effects: ["music_romantic"], colors: ["#ff3d00", "#ff1f7a"] },
      { name: "Fireplace", effects: ["music_fire"], colors: [] }, { name: "Northern lights", effects: ["music_aurora"], colors: [] },
      { name: "Heartbeat", effects: ["music_heart"], colors: ["#ff0030", "#5a00ff"] }, { name: "Disco", effects: ["music_sparkle"], colors: [] },
      { name: "Retro", effects: ["music_organ"], colors: [] }, { name: "Warm evening", effects: [], colors: ["#ff9a4d", "#ff5e62"], yours: true },
      { name: "My bass drop", effects: ["music_pulse"], colors: ["#00ffa2", "#7a00ff"], yours: true },
      { name: "Red light", effects: ["wave"], colors: ["#d0001c", "#70003c"] }, { name: "Velvet", effects: ["breathing"], colors: ["#5000c0", "#9a0060"] },
      { name: "Midnight", effects: ["twinkle"], colors: ["#7a3cff", "#0a14ff"] },
      { name: "Boudoir", effects: ["wave"], colors: ["#4b00c8", "#8a0070", "#c8001e", "#2a10ff"] },
      { name: "Neon noir", effects: ["comet"], colors: ["#ff0048", "#2a00ff"] },
      { name: "Slow jam", effects: ["music_romantic"], colors: ["#0a1aff", "#b0002e"] },
      { name: "Seduction", effects: ["music_romantic"], colors: ["#9a0024", "#5200c8"] },
      { name: "Ultraviolet", effects: ["music_bloom"], colors: ["#9000ff", "#1200a0"] },
      { name: "Red room", effects: ["music_pulse"], colors: ["#c8001a", "#5a00c8"] },
      { name: "After dark", effects: ["music_bloom", "music_heart", "music_romantic"], colors: ["#1a10c8", "#7a00a8", "#c0001c", "#6a0060"] }],
    effects,
    audio: appAsked ? appAudio(appAsked) : micAsked
      ? { device: micAsked === "usb" ? fakeMics[0].name : fakeMics[1].name, listening: false, kind: "microphone",
          source: micAsked === "usb" ? "mic-usb" : "default", missing: /[?&]missing/.test(location.search), appsOk, sync: { ms: 0, auto: true } }
      : { device: "Headphones (WH-1000XM4)", listening: false, kind: "bluetooth", source: "", missing: false, appsOk, sync: { ms: 200, auto: true } },
    show: { style: "Techno", ai: true, aiError: "", confidence: 0.62, genres: ["Techno", "Electronic music"],
      mood: "Exciting", section: "drop", scene: "chase16", bpm: 128, half: false, chord: /[?&]mycolors/.test(location.search) ? "" : "Am in C", mine: /[?&]mycolors/.test(location.search) },
    autoPaused: /[?&]paused/.test(location.search) ? Date.now() / 1000 + 50 * 60 : 0,
    okToWake: { on: /[?&]oktowake/.test(location.search), light: /[?&]oktowake/.test(location.search) ? "openrgb:QCK" : "", bed: "19:30", wake: "07:00", days: [0, 1, 2, 3, 4, 5, 6], dim: 8, minutes: 30,
      dimChoices: [2, 3, 5, 8, 10, 15, 20], minutesChoices: [15, 30, 60], phase: "", trial: false, text: /[?&]oktowake/.test(location.search) ? "Starts at 19:30 tonight." : "" },
    breakReminders: { on: false, lights: "", groups: [],
      kinds: [{ key: "look", title: "Look away", on: false, every: 20, choices: [20, 30, 45], color: "#3fc8b4", hint: "Every 20 minutes at the PC: look at something far away for 20 seconds." },
        { key: "stand", title: "Stand up and move", on: false, every: 60, choices: [30, 45, 60, 90], color: "#ffb347", hint: "Every 60 minutes at the PC: stand up and move around." },
        { key: "water", title: "Drink some water", on: false, every: 60, choices: [60, 90, 120], color: "#6cb8ff", hint: "Every 60 minutes at the PC: drink some water." }] },
    quietHours: { on: NIGHTSHOW, from: "23:00", to: "07:00", baby: true, scripts: false, same_as_night: false, hours: ["23:00", "07:00"], active: NIGHTSHOW, nightOn: /[?&]night/.test(location.search), nightHours: ["23:00", "07:00"] },
    showCalm: { on: true, quietOn: NIGHTSHOW, active: NIGHTSHOW, until: NIGHTSHOW ? "07:00" : "" },     // (the Light show page's "Calmer now" note)
    night: { on: /[?&]night/.test(location.search), from: "23:00", to: "07:00", max: 30, choices: [5, 10, 15, 20, 30, 40, 50, 60, 75],
      active: /[?&]night/.test(location.search), until: (() => { const d = new Date(); d.setDate(d.getDate() + (d.getHours() >= 7 ? 1 : 0)); d.setHours(7, 0, 0, 0); return d.getTime() / 1000; })() },
    // ?home: Someone's home mode is on (presence.py): the plan is what describe() says, made up here
    presence: { on: /[?&]home/.test(location.search), lights: "room", groups: [], when: "sunset", at: "17:30", off: "23:30",
      plan: { on: "17:20", off: "23:40", day: "tonight", changes: 2 }, going: false, lit: 0 },
    auto: (location.search.match(/[?&]auto=(cs2|lol|dota|rl|racing|elite|wt|call|live|game|video|music|app:[a-z0-9.]+)/) || [])[1] || null,
    // ?update=ready: downloaded and checked, waiting for a good moment; ?cantinstall: a folder it can't write to
    updating: { state: "idle", progress: 0, message: "", canInstall: !/[?&]cantinstall/.test(location.search),
      ready: /[?&]update=ready/.test(location.search) ? "0.9.19" : "" },
    // ?service: the setup installed this app and Glowstage Service runs; ?service=stopped: installed, but not running (Setup → App)
    service: /[?&]service(&|=|$)/.test(location.search)
      ? { setup: true, installed: true, running: !/[?&]service=stopped(&|$)/.test(location.search), reachable: !/[?&]service=stuck(&|$)/.test(location.search),
          // what the last boot (before sign-in) and shutdown did with the lights; ?service=partial: two controllers weren't found
          lights: { boot: /[?&]service=partial(&|$)/.test(location.search)
              ? { at: 1796288860, planned: 4, done: 2, missing: ["SteelSeries QCK Prism Cloth XL", "X870E AORUS ELITE WIFI7"], ended: "deadline" }
              : { at: 1796288860, planned: 4, done: 4, missing: [], ended: "done" },
            shutdown: { at: 1796234460, planned: 4, done: 4, missing: [] } } }
      : { setup: false, installed: false, running: false },
    restartedAfter: RESTARTED ? { kind: RESTARTED, at: Math.floor(Date.now() / 1000) - 600 } : null,   // (?restarted=frozen or =crash)
    whatsNew: /[?&]new/.test(location.search) ? { version: "0.9.18", items: [
      { title: "A light show on the beat", go: "show", text: "It keeps one tempo for a whole song and holds the beat through a break, so your lights are still on it when the drop comes." },
      { title: "One music style per song", go: "show:styles", text: "The style is what the whole song sounds like, so your lights no longer change style when a verse sounds different." },
      { title: "A light that doesn't answer", go: "setup:lights", text: "Its panel says what is wrong and what to check, and Try again really tries that light." },
      { title: "One line per light and key", go: "setup:keyboard", text: "Setup → Lights and Setup → Keyboard are short lists. Click a line for everything about it." },
      { title: "One list of what changed", go: "automatic", text: "What changed your lights, what did it, and Undo or Go back on every change you can take back." },
      { title: "A preset something uses", go: "presets", text: "Deleting a preset or a group says what else uses it, and a time in Schedule whose preset is gone is marked." }] } : null,
    remote: /[?&]phone/.test(location.search) ? { on: true, url: "http://192.168.178.23:52341/?k=q7Jd0aXv3K_bS9mPwE2yTg", error: "",
      api: "http://192.168.178.23:52341/do", key: "q7Jd0aXv3K_bS9mPwE2yTg" } : { on: false, url: "", error: "", api: "", key: "" },
    sleep: /[?&]sleep/.test(location.search) ? { started: Date.now() / 1000 - 300, until: Date.now() / 1000 + 1500, lights: 7 } : null,
    cycle: /[?&]cycle/.test(location.search) ? { names: ["Cozy", "Reading", "Late night"], minutes: 10, shuffle: false,
      now: "Cozy", next: "Reading", at: Date.now() / 1000 + 600 } : null,
    focus: /[?&]focus/.test(location.search) ? { phase: "work", round: 2, rounds: 4, work: 25, rest: 5, look: "Focus", at: Date.now() / 1000 + 18 * 60 } : null,
    countdown: /[?&]countdown/.test(location.search) ? { items: [
      ...(/[?&]countdownring/.test(location.search) ? [{ id: 1, label: "Tea", minutes: 5, end: Date.now() / 1000 - 20, ringSince: Date.now() / 1000 - 20 }]
        : [{ id: 1, label: "Tea", minutes: 5, end: Date.now() / 1000 + 272, ringSince: 0 }]),
      { id: 2, label: "Pizza", minutes: 15, end: Date.now() / 1000 + 780, ringSince: 0 }], serial: 2 } : null,
    newYear: { on: /[?&]newyear/.test(location.search), phase: "", trial: false, text: /[?&]newyear/.test(location.search) ? "Starts at 23:59:50 on 31 December 2026." : "" },
    breathe: /[?&]breathe/.test(location.search) ? { pattern: "calm", minutes: 3, color: "teal", group: "", started: Date.now() / 1000, breaths: 18 } : null,
    wallpaper: /[?&]wallpaper/.test(location.search) ? { since: Date.now() / 1000 - 120 } : null,
    wake: /[?&]wake/.test(location.search) ? { until: Date.now() / 1000 + 900, minutes: 30 } : null,
    appColor: { name: "Discord", color: "#5865f2", other: "icon", pick: "#3a6bff" },
    // ?album: a song plays (Album colors shows it and the cover's colors); without it nothing has played yet
    album: /[?&]album/.test(location.search) ? { text: "Golden Hour – Lena Marsh", playing: true, colors: ["#e0a13c", "#b8466e", "#3b5ba8", "#f1dcc0"] }
      : { text: "", playing: false, colors: [] },
    weather: { place: "the Netherlands", chosen: false, text: "Light rain, 7 °C", kind: "rain" },
    sun: { place: "Netherlands", sunrise: "08:18", sunset: "16:31", phase: "golden hour", kelvin: 3640, level: 0.9 },
    updateResult: (location.search.match(/[?&]result=(updated|update-failed)/) || [])[1] || "",
    recovered: /[?&]recovered\b/.test(location.search) ? "2026-11-26" : "",
    mqtt: { on: /[?&]mqtt/.test(location.search), host: /[?&]mqtt/.test(location.search) ? "192.168.1.20" : "", port: 1883, user: "", tls: false, base: "",
      defaultBase: "glowstage/my-pc", hasPassword: false, status: "off", text: "", lights: 0 },
    obs: { on: /[?&]obs/.test(location.search) || /[?&]auto=live/.test(location.search), port: 4455, when: "both", hasPassword: /[?&]obs/.test(location.search),
      status: "off", version: "", streaming: /[?&]auto=live/.test(location.search), recording: false, live: false, text: "", scene: "", scenes: [] },
    lockKeys: { on: /[?&]lockkeys/.test(location.search), which: ["caps", "num", "scroll"], color: "",   // (?nokeys: no keyboard it knows the keys of)
      keyboards: /[?&]nokeys/.test(location.search) ? [] : [{ id: "qmk:gx87", name: "Keyboard", locks: ["Caps Lock", "Scroll Lock"] }] },
    micMute: { key: /[?&]micmute/.test(location.search) ? "scroll" : "", light: "", call: false, color: "", muted: false, shown: false,   // (?nokeys: no keyboard it knows the keys of)
      keys: [{ id: "scroll", label: "Scroll Lock" }, { id: "pause", label: "Pause" }, { id: "esc", label: "Esc" }, { id: "caps", label: "Caps Lock" }, { id: "num", label: "Num Lock" }],
      keyboards: /[?&]nokeys/.test(location.search) ? [] : [{ id: "qmk:gx87", name: "Keyboard", keys: ["Scroll Lock", "Pause", "Esc", "Caps Lock"] }] },
    signalKeys: { on: /[?&]signalkeys/.test(location.search),
      keys: [{ id: "pause", label: "Pause" }, { id: "insert", label: "Insert" }, { id: "home", label: "Home" }, { id: "pageup", label: "Page Up" },
        { id: "pagedown", label: "Page Down" }, { id: "delete", label: "Delete" }, { id: "end", label: "End" }, { id: "printscreen", label: "Print Screen" }, { id: "esc", label: "Esc" }],
      signals: [{ id: "busy", label: "Busy", setting: "signal_keys_busy", key: "insert" }, { id: "net", label: "Internet down", setting: "signal_keys_net", key: "home" },
        { id: "rain", label: "Rain on the way", setting: "signal_keys_rain", key: "pageup" }, { id: "battery", label: "Battery low", setting: "signal_keys_battery", key: "pagedown" }],
      showing: [], keyboards: /[?&]nokeys/.test(location.search) ? [] : [{ id: "qmk:gx87", name: "Keyboard", keys: ["Pause", "Insert", "Home", "Page Up", "Page Down", "Delete", "End", "Print Screen", "Esc"] }] },
    battery: { present: /[?&]battery\b/.test(location.search), onBattery: /[?&]battery\b/.test(location.search), percent: /[?&]battery=low/.test(location.search) ? 12 : 64,
      text: "", active: false, shown: false },    // (?battery: a laptop on battery; ?battery=low: and the battery is low; filled in by batteryMock below)
    netWatch: { on: /[?&]netwatch/.test(location.search), light: /[?&]netwatch/.test(location.search) ? "wled:1" : "", shown: false, state: "", text: "" },    // (filled in by netWatchMock below)
    busy: { on: false, light: "", state: "", source: "", until: 0, text: "", shown: false, call: false, free: false, choices: [30, 60] },    // (filled in by busyMock below)
    rainWatch: { on: /[?&]rain\b/.test(location.search), light: /[?&]rain\b/.test(location.search) ? "wled:1" : "", shown: false, state: "", text: "" },    // (filled in by rainWatchMock below)
    airWatch: { on: /[?&]air\b/.test(location.search), light: /[?&]air\b/.test(location.search) ? "wled:1" : "", from: "poor", shown: false, state: "", text: "" },    // (filled in by airWatchMock below)
    timerKeys: { on: /[?&]timerkeys\b/.test(location.search), shown: false,
      keyboards: /[?&]nokeys/.test(location.search) ? [] : [{ id: "qmk:gx87", name: "Keyboard" }] },
    gameKeys: { on: /[?&]gamekeys\b/.test(location.search), more: [], color: "", shown: false,
      keyboards: /[?&]nokeys/.test(location.search) ? [] : [{ id: "qmk:gx87", name: "Keyboard" }] },
    hotkeyGlow: { on: /[?&]hotkeyglow\b/.test(location.search), mods: "Ctrl+Alt+Shift", shown: false,
      keyboards: /[?&]nokeys/.test(location.search) ? [] : [{ id: "qmk:gx87", name: "Keyboard" }] },
    volumeKeys: { on: /[?&]volume\b/.test(location.search), color: "", level: 0.42, muted: false, shown: false,   // (?nokeys: no keyboard it knows the keys of)
      keyboards: /[?&]nokeys/.test(location.search) ? [] : [{ id: "qmk:gx87", name: "Keyboard" }] },
    attention: { on: /[?&]attention/.test(location.search), lights: "", color: "#ffb000", glow: false, glowLight: "", fullScreen: true, failed: false, groups: [],
      programs: [["Discord", "#5865f2"], ["Teams", "#6264a7"], ["WhatsApp", "#25d366"], ["Slack", "#e01e5a"], ["Telegram", "#2aabee"], ["Signal", "#3a76f0"],
        ["Outlook", "#0078d4"], ["Thunderbird", "#0a84ff"], ["Steam", "#66c0f4"], ["Zoom", "#2d8cff"]].map(([name, color]) => ({ name, color })) },
    soundAlerts: { on: /[?&]soundalerts/.test(location.search), mic: "default", lights: "", listening: /[?&]soundalerts/.test(location.search), missing: false, device: "Microphone (USB)", error: "", last: null, groups: ["Hallway", "Bedroom"],
      kinds: [["alarm", "Smoke or fire alarm", true, "#ff2a2a", 5], ["baby", "Baby crying", true, "#ff8fc0", 3], ["phone", "Phone ringing", true, "#25d366", 3],
        ["doorbell", "Doorbell", true, "#ffb000", 3], ["knock", "Knocking", true, "#ff8c00", 2], ["dog", "Dog barking", false, "#2d9cff", 2],
        ["beep", "Beep or timer", false, "#ffffff", 2]].map(([key, label, on, color, rounds]) => ({ key, label, on, color, rounds,
        lights: key === "doorbell" ? "group:Hallway" : key === "alarm" ? "all" : "", lightsGone: key === "baby" })) },   // (the doorbell and the alarm have lights of their own; the baby's were removed)
    clap: { on: /[?&]clap/.test(location.search), lights: "room", groups: [], hasRoom: true, testing: false, heard: null,   // (add ?clap to start with it on)
      listening: /[?&]clap/.test(location.search), missing: false, device: "Microphone (USB)", error: "" },
    games: { cs2: { found: true, connected: /[?&]cs2\b/.test(location.search), fileThere: true, receiving: /[?&]cs2\b/.test(location.search),
      inMatch: /[?&]cs2\b/.test(location.search), team: "CT", health: 87 },
      lol: { on: /[?&]lol\b/.test(location.search), receiving: /[?&]lol\b/.test(location.search),
        inMatch: /[?&]lol\b/.test(location.search), team: "ORDER", health: 72 },
      dota: { found: true, connected: /[?&]dota\b/.test(location.search), fileThere: true, receiving: /[?&]dota\b/.test(location.search),
        inMatch: /[?&]dota\b/.test(location.search), team: "radiant", health: 64 },
      rl: { found: true, connected: /[?&]rl\b/.test(location.search), fileThere: true, receiving: /[?&]rl\b/.test(location.search),
        inMatch: /[?&]rl\b/.test(location.search), team: "orange", boost: 64 },
      elite: { on: /[?&]elite\b/.test(location.search), found: true, running: /[?&]elite\b/.test(location.search), where: /[?&]elite\b/.test(location.search) ? "in supercruise" : "" },
      wt: { on: /[?&]wt\b/.test(location.search), port: 8111, name: "", receiving: /[?&]wt\b/.test(location.search),
        inGame: /[?&]wt\b/.test(location.search), inVehicle: /[?&]wt\b/.test(location.search), kind: "air" },
      racing: { on: /[?&]racing\b/.test(location.search), forzaPort: 5300, f1Port: 20777, outgaugePort: 4444, gt7Address: "", receiving: /[?&]racing\b/.test(location.search),
        inRace: /[?&]racing\b/.test(location.search), game: (location.search.match(/[?&]racing=(Forza|F1 24|BeamNG.drive|Live for Speed|DiRT \/ GRID|iRacing|Assetto Corsa|Automobilista 2|Gran Turismo 7)/) || [])[1] || "Forza", seen: "", problem: "" } },
    settings: { recent_presets: ["Cozy", "Movie", "Late night"], recent_looks: ["aurora", "music_party", "fire", "screen"], recent_colors: ["#ff8800", "#2d9cff", "#ffb46b", "#9b59ff", "#00e0a0"], close_to_tray: true, start_minimized: false, restore_on_launch: true, autostart: false, show_strobe: true, glide: "smooth", white_leds: true, theme: (location.search.match(/[?&]theme=(light|system|dark)/) || [])[1] || "dark", ui_zoom: Number((location.search.match(/[?&]zoom=(90|100|115|130|150)\b/) || [])[1]) || 100, show_colors: /[?&]mycolors/.test(location.search) ? ["#ff3ca0", "#00d9ff", "#ffd000"] : [], show_colors_source: /[?&]albumshow/.test(location.search) ? "album" : /[?&]mycolors/.test(location.search) ? "mine" : "music", soft_flashes: /[?&]soft/.test(location.search), colorblind_signals: /[?&]colorblind/.test(location.search), newyear_countdown: /[?&]newyear/.test(location.search), auto_show: /[?&]auto=music/.test(location.search), show_input: appAsked ? `app:${appAsked}` : micAsked === "usb" ? "mic-usb" : micAsked, auto_game: "preset:Gaming", auto_video: "", auto_call: /[?&]auto=call/.test(location.search) ? "preset:Gaming" : "", auto_live: /[?&](auto=live|obs)/.test(location.search) ? "preset:Focus" : "",
      obs_scenes: /[?&]obs/.test(location.search) ? { "Starting soon": "preset:Chill", "Gameplay": "preset:Gaming", "Old scene": "preset:Cozy" } : {},
      lock_keys: /[?&]lockkeys/.test(location.search), lock_keys_which: ["caps", "num", "scroll"], lock_keys_color: "",
      signal_keys: /[?&]signalkeys/.test(location.search), signal_keys_busy: "insert", signal_keys_net: "home", signal_keys_rain: "pageup", signal_keys_battery: "pagedown",
      mic_mute_key: /[?&]micmute/.test(location.search) ? "scroll" : "", mic_mute_light: "", mic_mute_call: false, mic_mute_color: "",
      battery_ease: /[?&]battery\b/.test(location.search), battery_level: 30, battery_pause: true,
      battery_low: /[?&]battery=low/.test(location.search) ? 15 : 0, battery_low_light: "",
      net_watch: /[?&]netwatch/.test(location.search), net_watch_light: /[?&]netwatch/.test(location.search) ? "wled:1" : "",
      rain_watch: /[?&]rain\b/.test(location.search), rain_watch_light: /[?&]rain\b/.test(location.search) ? "wled:1" : "",
      air_watch: /[?&]air\b/.test(location.search), air_watch_light: /[?&]air\b/.test(location.search) ? "wled:1" : "", air_watch_from: "poor",
      busy_light: /[?&]busy\b/.test(location.search) ? "wled:1" : "", busy_free: /[?&]busy=free/.test(location.search), busy_call: /[?&]busy=call/.test(location.search),
      volume_keys: /[?&]volume\b/.test(location.search), volume_color: "", timer_keys: /[?&]timerkeys\b/.test(location.search), hotkey_keys_glow: /[?&]hotkeyglow\b/.test(location.search),
      game_keys: /[?&]gamekeys\b/.test(location.search), game_keys_more: [], game_keys_color: "",
      attention: /[?&]attention/.test(location.search), attention_lights: "", attention_color: "#ffb000", attention_glow: false, attention_glow_light: "", attention_full_screen: true,
      lights_on_at_startup: true, pc_lights_off_at_shutdown: true, room_lights_off_at_shutdown: true, away_lights: "", flow: false,
      idle_dim: /[?&]idledim\b/.test(location.search) ? 10 : 0, idle_dim_lights: "pc", idle_dim_level: 20,   // (?idledim: on, after 10 minutes)
      setup_done: !/[?&]tour\b/.test(location.search) },
  };
  // On battery: what battery.py tells the window, from the flag in the address (a desktop PC has no battery: ?battery adds one).
  function batteryMock() {
    const b = data.battery, s = data.settings;
    Object.assign(b, { text: b.present ? `${b.onBattery ? "On battery" : "Plugged in"}: ${b.percent}%` : "",
      active: b.present && b.onBattery && !!s.battery_ease, shown: b.present && b.onBattery && Number(s.battery_low) > 0 && b.percent < Number(s.battery_low) });
  }
  batteryMock();
  // The internet watch: what netwatch.py tells the window, from the switch, the light and the flag in the address.
  function netWatchMock() {
    const flag = (location.search.match(/[?&]netwatch=(down|unknown)/) || [])[1] || "";
    const s = data.settings, nw = data.netWatch;
    const watching = !!s.net_watch && !!s.net_watch_light;
    const state = !watching ? "off" : flag === "down" ? "down" : flag === "unknown" ? "unknown" : "up";
    Object.assign(nw, { on: !!s.net_watch, light: s.net_watch_light || "", state, shown: state === "down",
      text: !watching ? "" : state === "down" ? "Internet: down for 2 minutes" : state === "unknown" ? "Internet: can't tell on this PC" : "Internet: connected" });
  }
  netWatchMock();
  // The rain watch: what rainwatch.py tells the window, from the switch, the light and the flag in the address.
  function rainWatchMock() {
    const flag = (location.search.match(/[?&]rain=(now|dry|unknown)/) || [])[1] || "";
    const s = data.settings, rw = data.rainWatch;
    const watching = !!s.rain_watch && !!s.rain_watch_light;
    const state = !watching ? "off" : flag === "now" ? "now" : flag === "dry" ? "dry" : flag === "unknown" ? "unknown" : "soon";
    Object.assign(rw, { on: !!s.rain_watch, light: s.rain_watch_light || "", state, shown: state === "soon" || state === "now",
      text: { now: "Raining now", dry: "Dry for the next 30 minutes", unknown: "Can't tell right now", soon: "Rain expected around 17:45" }[state] || "" });
  }
  rainWatchMock();
  // The air watch: what airwatch.py tells the window, from the switch, the light, the band and the flag in the address.
  function airWatchMock() {
    const flag = (location.search.match(/[?&]air=(good|unknown)/) || [])[1] || "";
    const s = data.settings, aw = data.airWatch;
    const watching = !!s.air_watch && !!s.air_watch_light;
    const state = !watching ? "off" : flag === "unknown" ? "unknown" : flag === "good" ? "clear" : "show";
    const lamp = (data.devices.find(d => d.id === s.air_watch_light) || {}).name || "";
    Object.assign(aw, { on: !!s.air_watch, light: s.air_watch_light || "", from: s.air_watch_from || "poor", state, shown: state === "show",
      text: { clear: "Air is good (AQI 18)", unknown: "Can't tell right now", show: `Air is poor (AQI 64): ${lamp} is orange` }[state] || "" });
  }
  airWatchMock();
  // The busy light: what busy.py tells the window. Busy isn't kept across a restart, and neither is this (the address says where it starts).
  const busySaid = { said: (location.search.match(/[?&]busy=(call|free|off)/) || [])[1] || (/[?&]busy\b/.test(location.search) ? "busy" : ""), until: Date.now() / 1000 + 30 * 60 };
  function busyMock() {
    const s = data.settings, b = data.busy, hhmm = t => new Date(t * 1000).toTimeString().slice(0, 5);
    const watching = !!s.busy_light;
    const kind = !watching ? "" : busySaid.said === "busy" ? "busy" : busySaid.said === "free" ? "free" : (busySaid.said === "call" && s.busy_call) ? "busy" : "";
    const source = kind === "busy" ? (busySaid.said === "call" ? "call" : "you") : kind === "free" ? "you" : "";
    const until = kind === "busy" && source === "you" && busySaid.until ? busySaid.until : 0;
    Object.assign(b, { on: watching, light: s.busy_light || "", state: kind, source, until, call: !!s.busy_call, free: !!s.busy_free,
      text: kind === "free" ? "Free" : kind === "busy" ? (source === "call" ? "Busy: on a call" : until ? `Busy until ${hhmm(until)}` : "Busy") : "",
      shown: kind === "busy" || (kind === "free" && !!s.busy_free) });
  }
  busyMock();
  // (without ?groups there is no Desk group: only ?gone shows that time as one whose group was removed)
  if (!groupDefs.length && !GONE) Object.assign(data.schedules.find(s => s.lights === "group:Desk") || {}, { lights: "pc" });
  const STAGE_AUTO = JSON.parse(JSON.stringify(data.stage));      // (the first guesses, for set_stage's "put it back")
  // The empty states (see the top): the same sample data with the lights, and what hangs on them, taken away.
  const FRESH = /[?&]fresh\b/.test(location.search), NOLIGHTS = FRESH || /[?&]nolights\b/.test(location.search);
  if (NOLIGHTS) {
    Object.assign(data, { devices: [], hubs: [], stage: {}, show: null, locked: [], showExcluded: [], update: null });
    data.openrgb.message = "Connected \u00b7 detecting devices...";
  }
  if (FRESH) {
    Object.assign(data, { schedules: [], appLooks: [] });
    Object.assign(data.openrgb, { status: "offline", message: "OpenRGB isn't installed yet.", path: "", bundled: false, pawnio: false });
    Object.assign(data.settings, { setup_done: false, recent_colors: [] });
  }
  if (/[?&]alloffline\b/.test(location.search)) {   // (for two minutes already, so Home says so at once)
    for (const d of data.devices) Object.assign(d, { online: false, error: d.error || "Not responding" });
    Object.assign(data, { offlineAge: 120, show: null });
  }
  if (/[?&]drops\b/.test(location.search)) {   // ?drops: the Desk strip has dropped off 7 times today (Home's note, and a row in Check my setup)
    const strip = data.devices.find(d => d.id === "wled:1");
    strip.drops = { count: 7, last: Date.now() / 1000 - 40 * 60, today: true, until: Date.now() / 1000 + 6 * 3600 };
  }
  if (/[?&]nopresets\b/.test(location.search)) data.presets = [];
  const wledFx = ["Android", "Aurora", "Blink", "Bouncing Balls", "Breathe", "Candle", "Chase", "Colorloop", "Fire 2012",
    "Fireworks", "Lake", "Meteor", "Noise 1", "Pacifica", "Plasma", "Rainbow", "Ripple", "Sinelon", "Twinkle", "Wipe"]
    .map((name, i) => ({ id: String(i + 1), name }));
  const ok = result => Promise.resolve({ ok: true, result });
  let goneBefore = null;      // the preset saved over or deleted last, and its place (undo_preset)
  const keepPreset = at => { if (at >= 0) goneBefore = { at, preset: { ...data.presets[at] } }; };

  /** The light show's colors: its look follows where they come from ("In your colors" for your own and for a cover that is known). */
  function showColorsMock() {
    const source = data.settings.show_colors_source, mine = source === "mine" || (source === "album" && data.album.colors.length > 0);
    if (data.show) Object.assign(data.show, { mine, chord: mine ? "" : "Am in C" });
    data.revision++;
  }
  if (data.settings.show_colors_source === "album") showColorsMock();      // (?albumshow: the Light show page starts on the cover's colors)
  // ?album: the song changes every 12 seconds (the cover's colors with it), so the show's "From the album cover" can be seen following it
  if (/[?&]album/.test(location.search)) {
    const songs = [
      { text: "Golden Hour – Lena Marsh", playing: true, colors: ["#e0a13c", "#b8466e", "#3b5ba8", "#f1dcc0"] },
      { text: "Night Swim – The Quiet Hours", playing: true, colors: ["#2f6fd6", "#27b7a4", "#7a4fd6", "#9fd8ff"] },
      { text: "Red Clay Road – Juniper & Co", playing: true, colors: ["#d6452f", "#e8a23c", "#8c3b2a"] }];
    let at = 0;
    setInterval(() => { at = (at + 1) % songs.length; data.album = { ...songs[at] }; showColorsMock(); }, 12000);
  }

  /** The colors over the lights that are on (the real app places each light where it stands on the stage; here it is the order on the page). */
  function spreadOverLights(colors) {
    const lit = data.devices.filter(d => !d.hidden && d.state.on);
    lit.forEach((d, i) => {
      const at = Math.min(colors.length - 1, Math.floor(i / lit.length * colors.length));
      if (d.pixels <= 1 || colors.length === 1) Object.assign(d.state, { mode: "color", color: colors[at] });
      else Object.assign(d.state, { mode: "effect", effect: "gradient", color: colors[at], color2: colors[Math.min(colors.length - 1, at + 1)] });
    });
    data.activePreset = ""; data.revision++;
  }

  /** The same answer as palette_text.read(), for the few forms a preview needs (the real rules are in Python). */
  function readPaletteText(text, limit, least) {
    const EMPTY = "No colors found: paste hex codes like #ff8800, or a coolors.co link.";
    text = String(text || "").slice(0, 10000);
    const found = [], links = [];
    const hex2 = n => Math.round(Math.max(0, Math.min(255, n))).toString(16).padStart(2, "0");
    const add = c => { if (!found.includes(c)) found.push(c); };
    const listy = /^[\s,;:|/\-[\]{}()"'`#0-9a-f]*$/i.test(text.replace(/(?:https?:\/\/|(?:www\.)?(?:coolors\.co|lospec\.com|color\.adobe\.com)\/)\S*/gi, " "));
    const re = /(https?:\/\/[^\s"'<>\]]+|(?:www\.)?(?:coolors\.co|lospec\.com|color\.adobe\.com)\/[^\s"'<>\]]*)|\b(rgb|hsl)a?\(\s*([^()]*?)\s*\)|(?<![0-9a-z])(#?)([0-9a-f]{3,8})(?![0-9a-z])/gi;
    let m;
    while ((m = re.exec(text))) {
      if (m[1]) {
        const url = m[1].replace(/[.,;:!)]+$/, "");
        if (/lospec\.com/i.test(url)) links.push("Lospec links can't be read without opening the page, and Glowstage never opens links. Open it yourself and paste its hex codes here.");
        else if (/adobe/i.test(url)) links.push("Adobe Color links can't be read without opening the page, and Glowstage never opens links. Copy the hex codes from Adobe Color and paste those here.");
        else if (/coolors\.co/i.test(url)) {
          const seg = url.split("?")[0].split("/").find(p => /^[0-9a-f]{6}(-[0-9a-f]{6})*$/i.test(p));
          if (seg) seg.split("-").forEach(c => add("#" + c.toLowerCase())); else links.push("That link has no colors in it. Paste hex codes like #ff8800, or a coolors.co link.");
        } else links.push("That link can't be read: Glowstage never opens links. Paste hex codes like #ff8800, or a coolors.co link.");
      } else if (m[2]) {
        const v = m[3].split(/[,\s/]+/).filter(Boolean).map(parseFloat);
        if (v.length < 3 || v.some(Number.isNaN)) continue;
        if (m[2].toLowerCase() === "rgb") add("#" + v.slice(0, 3).map(hex2).join(""));
        else {
          const [hu, s, l] = [((v[0] % 360) + 360) % 360, Math.max(0, Math.min(100, v[1])) / 100, Math.max(0, Math.min(100, v[2])) / 100];
          const a = s * Math.min(l, 1 - l), f = n => { const k = (n + hu / 30) % 12; return (l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1))) * 255; };
          add("#" + [f(0), f(8), f(4)].map(hex2).join(""));
        }
      } else {
        const d = m[5].toLowerCase();
        if (m[4] && (d.length === 3 || d.length === 4)) add("#" + [...d.slice(0, 3)].map(c => c + c).join(""));
        else if (m[4] && (d.length === 6 || d.length === 8)) add("#" + d.slice(0, 6));
        else if (!m[4] && d.length === 6 && (listy || /\d/.test(d))) add("#" + d);
        else if (!m[4] && d.length === 3 && listy && /\d/.test(d)) add("#" + [...d].map(c => c + c).join(""));
      }
    }
    const out = { colors: found.slice(0, limit), found: found.length, problem: "", note: "" };
    if (!found.length) out.problem = links[0] || EMPTY;
    else if (found.length < least) out.problem = `Found only ${found.length} color${found.length === 1 ? "" : "s"}: this needs at least ${least}.`;
    else out.note = found.length > limit ? `Found ${found.length} colors; the first ${limit} are used.` : "";
    return out;
  }
  /** What countdown.py's describe() says: the ones whose time is up ring (for 10 minutes), then they are gone. null when none is left. */
  const countdownState = () => {
    const cd = data.countdown, now = Date.now() / 1000;
    if (!cd) return null;
    for (const c of cd.items) if (!c.ringSince && now >= c.end) c.ringSince = c.end;
    cd.items = cd.items.filter(c => !c.ringSince || now - c.ringSince < 600);
    if (!cd.items.length) { data.countdown = null; return null; }
    const clock = s => { const hr = Math.floor(s / 3600), mi = Math.floor(s % 3600 / 60), se = s % 60; return hr ? `${hr}:${String(mi).padStart(2, "0")}:${String(se).padStart(2, "0")}` : `${mi}:${String(se).padStart(2, "0")}`; };
    const items = cd.items.map(c => { const ring = !!c.ringSince, left = ring ? 0 : Math.max(0, Math.ceil(c.end - now)), name = c.label || `${c.minutes} min`;
      return { id: c.id, label: c.label, name, minutes: c.minutes, state: ring ? "ringing" : "running", left, at: ring ? now : c.end, clock: clock(left),
        text: ring ? `${name} is done` : `${name}: ${clock(left)} left` }; });
    return { items, ringing: items.some(i => i.state === "ringing"), count: items.length, max: 3, choices: [3, 5, 10, 15, 30], color: "#ff8a1f" };
  };
  // "Why did my lights change?": a few made-up entries, newest first (when, what, what did it)
  const CHANGES = () => {
    if (FRESH) return [];     // (nothing has happened yet)
    const now = Date.now() / 1000;
    return [{ at: now - 240, what: "Look Candle", by: "Schedule 19:00" }, { at: now - 700, what: "Discord wants your attention", by: "Program flash", kind: "pulse", lights: ["Desk strip"] },
      { at: now - 1500, what: "Brightness 40%", by: "Phone", step: 4 }, { at: now - 2400, what: "Internet is down: showing it on Desk strip", by: "Internet watch", kind: "signal", lights: ["Desk strip"] },
      { at: now - 3600, what: "Preset Movie night", by: "Game: Counter-Strike 2 is over" }, { at: now - 5400, what: "All off", by: "Night limit" },
      { at: now - 7200, what: "Color on Desk", by: "You, in the window", step: 2 }, { at: now - 100000, what: "All off", by: "Hotkey", step: 1 }];
  };
  // The changes above that can be taken back (their "step"), and one with no line of its own; ?undone adds what Redo brings back.
  const HISTORY = () => {
    const now = Date.now() / 1000;
    const steps = FRESH ? [] : [{ id: 4, what: "From your phone: Brightness 40%", at: now - 1500 }, { id: 3, what: "Breathing exercise", at: now - 2000 },
      { id: 2, what: "Color on Desk", at: now - 7200 }, { id: 1, what: "All off", at: now - 100000 }];
    const redo = /[?&]undone(?=&|$)/.test(location.search) ? [{ id: 5, what: "Preset Cozy", at: now - 120 }, { id: 6, what: "All on", at: now - 60 }] : [];
    return { steps, redo };
  };
  // "Coming up" on Home: what upcoming.py says. ?upcoming gives four sample rows (the first schedule's next time is skipped, as in
  // Setup → Schedule), ?upcoming=none gives none; without the flag the list is worked out from the sample schedules, the night limit
  // and the sleep timer, like the app does it (a window of 24 hours from now).
  const UPCOMING_FLAG = (location.search.match(/[?&]upcoming(?:=(\w+))?(?=&|$)/) || []);
  const doesNothing = s => (s.action.startsWith("preset:") && !data.presets.some(p => p.name === s.action.slice(7)))
    || (String(s.lights || "").startsWith("group:") && !groupDefs.some(g => g.name.toLowerCase() === s.lights.slice(6).toLowerCase()));
  // What uses a preset or a group (manager.preset_uses): the sample's times and automatic looks. ?uses=1 and ?uses=6 give that many.
  const usesOf = (name, times, kind) => {
    const n = (location.search.match(/[?&]uses=(\d)/) || [])[1];
    let uses = times.map(x => `${x.time} ${x.days.length === 7 ? "every day" : "on weekdays"}`);
    if (kind === "preset") for (const [key, words] of [["auto_game", "A game is full screen"], ["auto_call", "You're in a call"], ["auto_live", "You're on air"]])
      if (data.settings[key] === "preset:" + name) uses.push(words);
    if (n !== undefined) uses = ["07:00 on weekdays", "A game is full screen", "Adobe Photoshop 2025 is open", "Ctrl+Alt+Shift+4", "Presets in turn", "You're on air"].slice(0, +n);
    return { uses, after: uses.length ? `${uses.length === 1 ? "That" : "Those"} will do nothing without it.` : "" };
  };
  const UPCOMING = () => {
    if (UPCOMING_FLAG[1] === "none") return [];
    const now = new Date(), end = new Date(+now + 864e5), p2 = n => String(n).padStart(2, "0");
    const row = (at, what, source, kind, ref, extra = {}) => ({
      at: `${at.getFullYear()}-${p2(at.getMonth() + 1)}-${p2(at.getDate())}T${p2(at.getHours())}:${p2(at.getMinutes())}:00`,
      when: (at.toDateString() === now.toDateString() ? "Today " : "Tomorrow ") + `${p2(at.getHours())}:${p2(at.getMinutes())}`,
      what, source, kind, ref, canSkip: false, ...extra });
    const out = [], at = (h, m, day) => new Date(now.getFullYear(), now.getMonth(), now.getDate() + day, h, m);
    const next = (h, m) => at(h, m, 0) > now ? at(h, m, 0) : at(h, m, 1);     // (the next time the clock shows h:m)
    const sched = (i, h, m, what) => {      // (a schedule of the sample list at the time it runs; skipped as Setup says)
      const s = data.schedules[i];
      return row(next(h, m), what, `Schedule: ${s.time}${s.offset ? (s.offset > 0 ? "+" : "") + s.offset : ""}`, "schedule", "schedules",
        s.skip ? { index: i, entry: { ...s }, skipped: true } : { index: i, entry: { ...s }, canSkip: !s.date });
    };
    if (UPCOMING_FLAG.length) return [sched(6, 22, 7, "Room lights on"), sched(0, 23, 0, "Late night preset"),
      row(next(23, 0), "Night limit starts: lights stay under 30%", "Night limit", "night_limit", "night-limit"),
      sched(3, 6, 30, "Wake-up light, ready at 07:00, then Focus")].sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : 0));
    data.schedules.forEach((s, i) => {
      if (s.enabled === false || s.date || doesNothing(s)) return;
      const sun = (data.sun[s.time] || s.time).split(":").map(Number);      // (sunrise and sunset at the times Setup shows)
      const early = /^wake:(\d+)/.test(s.action) ? +s.action.slice(5) : 0, mins = sun[0] * 60 + sun[1] + (s.offset || 0) - early;
      for (const day of [0, 1]) {
        const when = at(0, mins, day);
        if (when <= now || when > end || !s.days.includes((when.getDay() + 6) % 7)) continue;
        const name = s.action.startsWith("preset:") ? s.action.slice(7) + " preset" : s.action === "off" || s.action === "on" ? "Lights " + s.action
          : s.action.startsWith("sleep:") ? `Fade off over ${s.action.slice(6)} min` : s.action.startsWith("wake:") ? "Wake-up light" : "Light show starts";
        const skipped = s.skip === `${when.getFullYear()}-${p2(when.getMonth() + 1)}-${p2(when.getDate())}`;
        out.push(row(when, name, `Schedule: ${s.time}${s.offset ? (s.offset > 0 ? "+" : "") + s.offset : ""}`, "schedule", "schedules",
          { index: i, entry: { ...s }, canSkip: !skipped, ...(skipped ? { skipped: true } : {}) }));
      }
    });
    if (data.night.on) for (const [t, what] of [[data.night.from, `Night limit starts: lights stay under ${data.night.max}%`], [data.night.to, "Night limit ends"]]) {
      const [h, m] = t.split(":").map(Number), when = at(h, m, +(at(h, m, 0) <= now));
      out.push(row(when, what, "Night limit", "night_limit", "night-limit"));
    }
    if (data.sleep) out.push(row(new Date(data.sleep.until * 1000), "Lights fade out and switch off", "Sleep timer", "sleep", "home:#sleep-timer"));
    return out.sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : 0));
  };
  // "What's switched on": what overview.py says, made from the sample settings (nothing on a first start)
  const AUTOMATIC = () => {
    if (FRESH) return [];
    const s = data.settings, out = [], add = (id, title, detail, go) => out.push({ id, title, detail, go });
    const at = ts => new Date(ts * 1000).toTimeString().slice(0, 5);
    const light = id => { const d = data.devices.find(x => x.id === id); return d ? d.name : "a light that isn't here"; };
    const count = countdownState();
    if (count) add("countdown", "Countdown", count.items.slice(0, 2).map(i => i.text).join(" and ") + ".", "home:#countdown");
    if (data.focus) add("focus", "Focus timer", `Focus \u00b7 round ${data.focus.round} of ${data.focus.rounds}. Then a break of ${data.focus.rest} minutes: your lights turn soft green.`, "home:#focus-timer");
    if (data.sleep) add("sleep", "Sleep timer", `Your lights fade out and switch off at ${at(data.sleep.until)}.`, "home:#sleep-timer");
    if (data.wake) add("wake", "Waking you up", `Your lights come up slowly until ${at(data.wake.until)}.`, "home:#home-notes");
    if (data.wallpaper) add("wallpaper", "Following your wallpaper", "Your lights take the colors of your wallpaper.", "home:#home-notes");
    if (data.show) add("show", "Light show", "Your lights move to the music.", "page:show");
    if (s.auto_paused_until || data.autoPaused) add("paused", "Automatic looks are paused", `Until ${at(data.autoPaused || s.auto_paused_until)}. Games, calls, apps and the rest leave your lights alone until then.`, "home:#home-notes");
    const preset = v => String(v || "").startsWith("preset:") ? v.slice(7) : v === "screen" ? "Screen sync" : v === "show" ? "the light show" : "";
    if (preset(s.auto_game)) add("auto_game", "A game in full screen", `When a game is full screen: ${preset(s.auto_game)}.`, "auto_game");
    if (preset(s.auto_video)) add("auto_video", "A video in full screen", `When a video is full screen: ${preset(s.auto_video)}.`, "auto_video");
    if (preset(s.auto_call)) add("auto_call", "A call", `When your camera or microphone is on: ${preset(s.auto_call)}.`, "auto_call");
    if (preset(s.auto_live)) add("auto_live", "On air in OBS", `When you stream or record: ${preset(s.auto_live)}.`, "auto_live");
    const apps = (data.appLooks || []).filter(a => preset(a.action));
    if (apps.length) add("app_looks", "A look while an app is open", `${apps.length} app${apps.length === 1 ? "" : "s"}: ${apps.map(a => a.name).join(", ")}.`, "app-looks");
    if (s.auto_show) add("auto_show", "When music plays", "The light show starts by itself.", "auto_show");
    if (s.away_lights) add("away_lights", "When you step away", `When the PC locks, its screen goes off or it sleeps, ${s.away_lights === "pc" ? "the PC's lights" : "all your lights"} go off.`, "away_lights");
    if (s.idle_dim) add("idle_dim", "Dim when you're idle", `After ${s.idle_dim} minutes without the keyboard or mouse, ${s.idle_dim_lights === "all" ? "all your lights" : "the PC's lights"} dim to ${s.idle_dim_level}% of their brightness, and come back when you touch a key or the mouse.`, "idle_dim");
    if (s.attention) add("attention", "Pulse when a program wants you", "A soft pulse on all lights when a program flashes its taskbar button.", "attention");
    if (data.battery.present && (s.battery_ease || s.battery_low)) {
      const parts = [];
      if (s.battery_ease) parts.push(`While the laptop runs on battery, the PC's lights ${s.battery_level === 0 ? "go off" : `dim to ${s.battery_level}%`}${s.battery_pause !== false ? " and moving looks hold still" : ""}; the charger brings everything back`);
      if (s.battery_low) parts.push(`A PC light turns a dim amber when the battery is below ${s.battery_low}%`);
      const text = parts.join("; ");
      add("battery", "Go easy on battery", text[0].toUpperCase() + text.slice(1) + ".", "battery");
    }
    if (data.busy.on && (data.busy.state === "busy" || s.busy_call || (data.busy.state === "free" && s.busy_free))) {
      const parts = [];
      if (data.busy.state === "busy") parts.push(`${data.busy.text}: ${light(s.busy_light)} is red`);
      else if (data.busy.state === "free" && s.busy_free) parts.push(`You're free: ${light(s.busy_light)} is a soft green`);
      if (s.busy_call) parts.push(`${light(s.busy_light)} turns red while you're on a call (a camera or microphone in use)`);
      add("busy", "Busy light", parts.join(". ") + ".", "busy");
    }
    if (s.net_watch) add("net_watch", "Internet is down", `${light(s.net_watch_light)} turns a dim warning color while the PC has no internet.`, "net-watch");
    if (s.air_watch) add("air_watch", "Poor air outside", `${light(s.air_watch_light)} takes a soft color while the air outside is poor.`, "air-watch");
    if (s.rain_watch) add("rain_watch", "Rain on the way", `${light(s.rain_watch_light)} turns a soft blue while rain is expected in the next 30 minutes.`, "rain-watch");
    const mine = (data.schedules || []).filter(x => x.enabled !== false);
    if (mine.length) {
      const name = x => x.action.startsWith("preset:") ? x.action.slice(7) + (x.over ? ` over ${x.over} minutes` : "")
        : x.action.startsWith("wake:") ? "Wake-up" + (x.then && data.presets.some(p => p.name === x.then) ? `, then ${x.then}` : "")
        : x.action === "off" ? "All off" : "All on";
      const next = mine.find(x => /^\d\d:\d\d$/.test(x.time) && !x.skip) || mine[0], skipped = mine.filter(x => x.skip);
      add("schedules", "Schedules", `${mine.length} schedule${mine.length === 1 ? "" : "s"}. Next: ${name(next)} at ${next.time}.`
        + (skipped.length ? ` Skipping ${name(skipped[0])} at ${skipped[0].time} tomorrow${skipped.length > 1 ? ` (and ${skipped.length - 1} more)` : ""}.` : ""), "schedules");
      if (!/^\d{4}-/.test(next.date || "")) out[out.length - 1].skip = { index: data.schedules.indexOf(next), entry: next, label: `${name(next)} at ${next.time}` };
    }
    if (data.night.on) add("night_limit", "Night limit", `From ${data.night.from} to ${data.night.to} no light goes above ${data.night.max}%.`, "night-limit");
    if (data.quietHours.on) add("quiet_hours", "Quiet hours", `From ${data.quietHours.hours[0]} to ${data.quietHours.hours[1]} nothing flashes your lights by itself.`, "quiet-hours");
    if (data.okToWake.on) add("ok_to_wake", "OK to wake", `${light(data.okToWake.light)} is amber from ${data.okToWake.bed} until ${data.okToWake.wake}, then it shows you can get up.`, "ok-to-wake");
    if (data.presence.on) add("presence", "While you're away", `Lights come on around sunset and go off around ${data.presence.off}, so it looks like someone's home.`, "presence");
    if (data.newYear.on) add("newyear", "New year countdown", data.newYear.text || "On New Year's Eve your lights count down to midnight.", "newyear");
    if (data.remote && data.remote.on) add("remote", "Phone remote", "Your phone can control your lights on this network.", "phone");
    if (data.mqtt.on) add("mqtt", "Home Assistant (MQTT)", `Your lights, presets and signals show up in Home Assistant through ${data.mqtt.host || "your broker"}.`, "mqtt");
    if (s.hotkeys) add("hotkeys", "Hotkeys", "Keys work from any program, also in a game.", "hotkeys");
    if (s.auto_update) add("auto_update", "Automatic updates", "New versions install by themselves when nobody is using the PC.", "auto-update");
    for (const it of out) {
      if (STOPS[it.id]) it.stop = STOPS[it.id][0];
      else if (!KEEPS_BUTTON.includes(it.id)) it.off = true;
    }
    return out;
  };
  // "What's switched on": what has a Stop, what has no switch (only the way to its setting), and switching (overview.py)
  const STOPS = { countdown: ["Stop", () => { data.countdown = null; }], focus: ["Stop", () => { data.focus = null; }], sleep: ["Stop", () => { data.sleep = null; }],
    wake: ["Stop", () => { data.wake = null; }], breathe: ["Stop", () => { data.breathe = null; }], cycle: ["Stop", () => { data.cycle = null; }],
    wallpaper: ["Stop", () => { data.wallpaper = null; }], show: ["Stop", () => { data.show = null; }], paused: ["Resume", () => { data.autoPaused = 0; data.settings.auto_paused_until = 0; }] };
  const KEEPS_BUTTON = ["games", "obs_scenes", "app_looks", "remote", "mqtt"];
  const switchedOff = {};     // id -> what it was
  const PART_DATA = { night_limit: "night", quiet_hours: "quietHours", ok_to_wake: "okToWake", presence: "presence" };
  const OFF_SETTINGS = { auto_game: { auto_game: "" }, auto_video: { auto_video: "" }, auto_call: { auto_call: "" }, auto_live: { auto_live: "" }, auto_show: { auto_show: false },
    away_lights: { away_lights: "" }, idle_dim: { idle_dim: 0 }, battery: { battery_ease: false, battery_low: 0 }, attention: { attention: false }, busy: { busy_light: "" },
    net_watch: { net_watch: false }, rain_watch: { rain_watch: false }, air_watch: { air_watch: false }, newyear: { newyear_countdown: false }, hotkeys: { hotkeys: false }, auto_update: { auto_update: false } };
  const automaticSwitch = (id, on) => {
    const s = data.settings;
    if (STOPS[id] && !on) STOPS[id][1]();
    else if (PART_DATA[id]) data[PART_DATA[id]].on = on;
    else if (id === "schedules" || id === "wake_up") {
      const mine = x => id === "schedules" || x.action.startsWith("wake:");
      if (!on) { switchedOff[id] = data.schedules.filter(x => x.enabled !== false && mine(x)); for (const x of switchedOff[id]) x.enabled = false; }
      else for (const x of switchedOff[id] || []) x.enabled = true;
    } else if (OFF_SETTINGS[id]) {
      if (!on) switchedOff[id] = Object.fromEntries(Object.keys(OFF_SETTINGS[id]).map(k => [k, s[k]]));
      Object.assign(s, on ? switchedOff[id] : OFF_SETTINGS[id]);
      if (id === "newyear") data.newYear.on = on;
      if (id === "net_watch") netWatchMock();
      if (id === "battery") batteryMock();
    } else return Promise.resolve({ ok: false, error: "That can't be switched off here. Open its setting." });
    data.revision++;
    return ok(AUTOMATIC());
  };
  const colorTests = {};   // lights that run the color test: id -> when it started
  // OBS: what the status line says for the switch, by flag (?obs connected, ?obswrong refused, ?obsdown not running; ?auto=live streaming).
  const obsFake = () => {
    const o = data.obs, q = location.search;
    const status = !o.on ? "off" : /[?&]obswrong/.test(q) ? "password" : /[?&]obsdown/.test(q) ? "waiting" : "connected";
    const live = status === "connected" && (o.streaming || o.recording) && (o.when === "both" || (o.when === "stream" ? o.streaming : o.recording));
    Object.assign(o, { scenes: status === "connected" ? ["Starting soon", "Gameplay", "Be right back", "Ending"] : [], scene: status === "connected" ? "Gameplay" : "",
      status, version: status === "connected" ? "30.2" : "", live,
      text: status === "connected" ? (live ? "Live now" : "Connected to OBS 30.2")
        : status === "password" ? "OBS didn't accept the password"
        : status === "waiting" ? "OBS isn't running, or its WebSocket server is off" : "" });
  };
  obsFake();
  // Home Assistant (MQTT): the status line for the switch (?mqttwrong refused, ?mqttdown not reachable).
  const mqttFake = () => {
    const o = data.mqtt, q = location.search;
    const status = !o.on ? "off" : /[?&]mqttwrong/.test(q) ? "refused" : /[?&]mqttdown/.test(q) ? "unreachable" : "connected";
    Object.assign(o, { status, text: { connected: "Connected to the broker", refused: "The broker didn't accept the username or password",
      unreachable: "Can't reach the broker" }[status] || "" });
  };
  mqttFake();
  // Razer: the made-up lights come and go with the switch (?razerdown: Synapse isn't running).
  const razerFake = () => {
    const z = data.razer, q = location.search, specs = { keyboard: ["Razer keyboard", 132], mouse: ["Razer mouse", 63], headset: ["Razer headset", 5],
      mousepad: ["Razer mouse mat", 15], keypad: ["Razer keypad", 20], chromalink: ["Razer Chroma Link", 5] };
    const down = /[?&]razerdown/.test(q);
    z.status = !z.on ? "off" : down ? "waiting" : "connected";
    z.text = z.status === "connected" ? "Connected to Razer Synapse" : z.status === "waiting" ? "Razer Synapse isn't running, or Chroma Connect isn't installed in it" : "";
    data.devices = data.devices.filter(d => d.kind !== "razer");
    if (z.on) for (const t of z.types) data.devices.push({ id: "razer:" + t, kind: "razer", group: "pc", name: specs[t][0], online: !down,
      error: down ? "Razer Synapse isn't running" : null, pixels: specs[t][1], hasNative: false, label: `Razer Chroma \u00b7 ${specs[t][1]} zones`,
      hidden: false, balance: { warmth: 0, max: 100, order: "RGB" }, zones: [], state: st({ color: "#44d62c", brightness: 80 }) });
    z.lights = down ? 0 : (z.on ? z.types.length : 0);
  };
  razerFake();
  // SteelSeries GG (beta): the switch adds the lights for the ticked types (?steelseries: on from the start, ?steelseriesdown: GG isn't running).
  const steelFake = () => {
    const s = data.steelseries, down = /[?&]steelseriesdown/.test(location.search);
    const kinds = { keyboard: ["SteelSeries keyboard", 132, "SteelSeries GG · per key · 132 keys", "KEYBOARD"],
      mouse: ["SteelSeries mouse", 8, "SteelSeries GG · 8 zones", "MOUSE"], headset: ["SteelSeries headset", 2, "SteelSeries GG · 2 zones", "HEADSET"] };
    data.devices = data.devices.filter(d => d.kind !== "steelseries");
    if (s.on) for (const t of s.types) {
      const [name, pixels, label, deviceType] = kinds[t];
      data.devices.push({ id: "steelseries:" + t, kind: "steelseries", group: "pc", name, online: !down, error: down ? "SteelSeries GG isn't running" : null,
        pixels, hasNative: false, label, deviceType, state: st({ mode: "effect", effect: "music_show", speed: 70 }), hidden: false });
    }
    Object.assign(s, { status: !s.on ? "off" : !s.types.length ? "idle" : down ? "waiting" : "connected",
      message: !s.on ? "" : !s.types.length ? "Pick the devices to light" : down ? "SteelSeries GG isn't running"
        : `Connected to SteelSeries GG · ${s.types.length} light${s.types.length === 1 ? "" : "s"}` });
  };
  steelFake();
  // A made-up 128 BPM show: a block chasing across the front, the back wall pumping on the beat.
  const live = () => {
    const t = performance.now() / 1000, beat = t / (60 / 128), pal = [[0, 229, 255], [255, 0, 200], [42, 75, 255]];
    const c = pal[Math.floor(beat / 4) % 3], pump = Math.exp(-(beat % 1) * 3);
    const out = {};
    for (const d of data.devices) {
      // (only the music looks are simulated here; the rest show their own colors)
      if (!d.online || !d.state.on || d.state.mode !== "effect" || !d.state.effect.startsWith("music")) continue;
      const s = data.stage[d.id] || { start: 0, end: 1, layer: "front" }, n = Math.min(24, Math.max(1, d.pixels));
      out[d.id] = Array.from({ length: n }, (_, i) => {
        let v;
        if (s.layer === "back") v = 0.15 + 0.85 * pump;
        else {
          const x = s.start + (s.end - s.start) * (i + 0.5) / n, pos = (beat / 2) % 2 < 1 ? (beat / 2) % 1 : 1 - (beat / 2) % 1;
          v = 0.06 + 0.94 * Math.max(0, 1 - Math.abs(x - pos) / 0.18) ** 1.5;
        }
        return "#" + c.map(k => Math.round(k * v).toString(16).padStart(2, "0")).join("");
      });
    }
    return out;
  };
  // The keys for the hotkeys (hotkeys.py does this for real): the same rules in short, so the dialog works here.
  const HK = {
    acts: [["lights", "All lights on or off", "Ctrl+Alt+Shift+L"], ["pc_power", "The PC's lights on or off", ""], ["room_power", "The room's lights on or off", ""],
      ["show", "The light show on or off", "Ctrl+Alt+Shift+S"], ["brighter", "Brighter (hold it to keep going)", "Ctrl+Alt+Shift+Up"],
      ["darker", "Darker (hold it to keep going)", "Ctrl+Alt+Shift+Down"], ["sleep", "Sleep timer: fade out in 30 minutes, or cancel it", "Ctrl+Alt+Shift+N"],
      ["undo", "Undo", "Ctrl+Alt+Shift+Z"], ["next_preset", "Next preset", ""], ["prev_preset", "Previous preset", ""],
      ["focus", "Focus timer: start it, or stop it", ""], ["breathe", "Breathing exercise: start it, or stop it", ""], ["stop_cycle", "Stop presets in turn", ""], ["wallpaper", "Colors from my wallpaper", ""], ["pause_auto", "Automatic looks: pause for an hour, or resume", ""],
      ["mic_mute", "Mute the microphone, or unmute it (for every program)", ""], ["busy", "I'm busy, or I'm free (the busy light)", ""]],
    over: {},
    reserved: ["Ctrl+C", "Ctrl+V", "Ctrl+X", "Ctrl+Z", "Ctrl+Y", "Ctrl+A", "Ctrl+S", "Alt+F4", "Alt+Tab", "Alt+Space", "Ctrl+Alt+Delete", "Win+L", "Win+D", "Win+E", "Win+R", "Win+Tab", "Win+Space"],
    keyNames: /^([A-Z0-9]|F([1-9]|1\d|2[0-4])|Up|Down|Left|Right|Home|End|PageUp|PageDown|Insert|Delete|Space|Tab|Num[0-9*+\-./])$/,
    positions: () => [...Array(9)].map((_, n) => [`preset_${n + 1}`, `Preset ${n + 1}`, `Ctrl+Alt+Shift+${n + 1}`]),
    keys() {
      const out = {}, used = new Set(), names = data.presets.map(p => p.name);
      const ids = [...this.acts, ...this.positions()].map(a => [a[0], a[2]])
        .concat(Object.keys(this.over).filter(k => k.startsWith("preset:") && names.includes(k.slice(7))).map(k => [k, ""]));
      for (const [id, def] of ids) {
        const raw = id in this.over ? this.over[id] : def;
        out[id] = raw && !used.has(raw) ? raw : "";
        if (out[id]) used.add(raw);
      }
      return out;
    },
    list() {
      const keys = this.keys(), names = data.presets.map(p => p.name);
      const row = (id, label, def, section, more = {}) => ({ id, label, key: keys[id], default: def, taken: false, section, ...more });
      return { enabled: !!data.settings.hotkeys, presets: names, actions: [
        ...this.acts.map(([id, label, def]) => row(id, label, def, "actions")),
        ...this.positions().map(([id, label, def], n) => row(id, label, def, "positions", { detail: names[n] || "" })),
        ...Object.keys(keys).filter(k => k.startsWith("preset:")).map(k => row(k, k.slice(7), "", "named"))] };
    },
    publish() {
      const keys = this.keys(), all = this.list().actions;
      data.hotkeyKeys = all.filter(a => keys[a.id]).map(a => ({ id: a.id, label: a.label, key: keys[a.id] }));
      data.revision++;
    },
    check(text) {   // the combination written the one way it's kept, or the reason it can't be a hotkey
      const parts = String(text).split("+").map(p => p.trim()), key = parts.pop() || "";
      const mods = ["Ctrl", "Alt", "Shift", "Win"].filter(m => parts.includes(m));
      if (!HK.keyNames.test(key)) throw new Error(`Glowstage can't use the key ${key}`);
      if (!mods.length && !/^F(1[3-9]|2[0-4])$/.test(key)) throw new Error("Add Ctrl, Alt, Shift or Windows: a key on its own would stop working in every program. (Only F13 to F24 can go without.)");
      if (mods.join() === "Shift" && /^([A-Z0-9]|Space)$/.test(key)) throw new Error("Shift on its own would take capital letters from every program: add Ctrl, Alt or Windows too");
      const combo = [...mods, key].join("+");
      if (HK.reserved.includes(combo)) throw new Error(`${combo} is already used by Windows or nearly every program: choose another combination`);
      return combo;
    },
    set(id, text) {
      const combo = text === "" ? "" : this.check(text), list = this.list().actions, mine = list.find(a => a.id === id);
      if (!mine) throw new Error("There's no such action");
      const other = combo && list.find(a => a.id !== id && a.key === combo);
      if (other) throw new Error(`${combo} is already the key for ${other.label}: clear that one first`);
      if (combo === mine.default && !id.startsWith("preset:")) delete this.over[id]; else this.over[id] = combo;
      this.publish();
      return this.list();
    },
  };
  HK.publish();
  const grp = fn => { try { return ok(fn()); } catch (e) { return Promise.resolve({ ok: false, error: e.message }); } };
  const findGroup = name => { const g = groupDefs.find(x => x.name.toLowerCase() === String(name).trim().toLowerCase());
    if (!g) throw new Error("There's no such group"); return g; };
  const groupName = (name, self) => { name = String(name || "").trim();
    if (!name) throw new Error("Give the group a name");
    if (name.length > 24) throw new Error("A group name can be 24 letters at most");
    if (groupDefs.some(g => g !== self && g.name.toLowerCase() === name.toLowerCase())) throw new Error(`There's already a group called ${name}`);
    return name; };
  const ticked = ids => { if (!ids || !ids.length) throw new Error("Choose at least one light");
    if (ids.some(i => !data.devices.some(d => d.id === i && !d.hidden))) throw new Error("One of those lights is gone");
    return [...new Set(ids)]; };
  const groupDevices = g => data.devices.filter(d => g.ids.includes(d.id) && !d.hidden);
  const hk = fn => { try { return ok(fn()); } catch (e) { return Promise.resolve({ ok: false, error: e.message }); } };
  // "Check my setup": a mixed result (a light that doesn't answer, OpenRGB stopped, a Public network); the buttons fix their row.
  const ALLFINE = /[?&]check=fine\b/.test(location.search);   // ?check=fine: nothing needs a look
  const check = { t0: 0, fixed: new Set(), rows() {
    const R = (id, title, level, text, extra = {}) => ({ id, title, level, word: { ok: "OK", warn: "Look at", bad: "Problem", unknown: "Couldn't check" }[level], text, details: [], action: null, tip: "", ...extra });
    const f = this.fixed;
    return [
      R("lights", "Lights", "warn", "8 lights found, 7 answering.", { details: ["Shapes: Not responding. Check it has power. If it was reset, pair it again in Setup."], action: { do: "search", label: "Find new lights" } }),
      ...(/[?&]drops\b/.test(location.search) ? [R("drops_wled:1", "Connection: Desk strip", "warn", `Desk strip lost its connection 7 times today (last at ${new Date(Date.now() - 40 * 60e3).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}).`,
        { tip: "Switch off WiFi sleep in its WiFi settings, keep it on 2.4 GHz and near the router, and give it a fixed address in your router (a DHCP reservation)." })] : []),
      f.has("start_openrgb") ? R("openrgb", "OpenRGB", "ok", "OpenRGB is running and found 2 devices in your PC.")
        : R("openrgb", "OpenRGB", "bad", "OpenRGB isn't running, so the lights in your PC can't be reached.", { action: { do: "start_openrgb", label: "Start OpenRGB" } }),
      R("network", "Network lights", "ok", "This PC is on your network (192.168.1.23); 6 network lights found, last looked 12 seconds ago."),
      R("remote", "Phone remote", "warn", "Listening at http://192.168.1.23:49733, but your network is set to Public.",
        { tip: "Your network is set to Public, so phones may not reach Glowstage. Set it to Private in Windows Settings → Network & internet (open your connection and choose Private network). Glowstage never changes that for you." }),
      R("sound", "Sound for the light show", "ok", "Glowstage can hear what Headphones (WH-1000XM4) plays."),
      R("screen", "Screen sync", "ok", "2 displays found: Main display · 2560 × 1440, Right display · 1920 × 1080."),
      R("game_cs2", "Counter-Strike 2", "bad", "The small file in its cfg folder is gone.", { action: { do: "game_cs2", label: "Put it back" }, tip: "Counter-Strike 2 reads it when it starts, so restart the game afterwards." }),
      R("updates", "Updates", "ok", "You have 0.9.9, the newest one Glowstage knows of (checked today at 09:41)."),
      R("backups", "Backups", "ok", "9 backups, the newest from yesterday at 21:15."),
      R("settings", "Settings file", "ok", "It's readable (48 KB, last saved today at 13:58)."),
    ].filter(r => !(r.id === "game_cs2" && f.has("game_cs2")))
      .map(r => ALLFINE && r.level !== "ok" ? { ...r, level: "ok", word: "OK", action: null, tip: "", details: [], text: "All good." } : r);
  } };
  if (/[?&]check\b/.test(location.search)) setTimeout(() => { go("setup"); openCheck(); }, 1200);
  window.pywebview = { api: {
    get_hotkeys: () => ok(HK.list()),
    set_hotkey: (id, key) => hk(() => HK.set(id, key)),
    clear_hotkey: id => hk(() => HK.set(id, "")),
    add_preset_hotkey: name => hk(() => { if (!data.presets.some(p => p.name === name)) throw new Error("There's no such preset"); HK.over["preset:" + name] ??= ""; HK.publish(); return HK.list(); }),
    remove_preset_hotkey: name => hk(() => { delete HK.over["preset:" + name]; HK.publish(); return HK.list(); }),
    reset_hotkeys: () => hk(() => { HK.over = {}; HK.publish(); return HK.list(); }),
    pause_hotkeys: () => ok(), resume_hotkeys: () => ok(),
    get_state: () => { const state = JSON.parse(JSON.stringify(data)), f = state.focus;
      state.countdown = countdownState();
      state.history = HISTORY();
      state.automaticCount = AUTOMATIC().length;
      { const all = CHANGES(), real = all.find(c => !c.kind), top = all[0];     // (like the app: the newest real change, or a pulse or signal that is newer and under a minute old; the list is change_log)
        state.lastChange = !top ? null : (!real || (top !== real && Date.now() / 1000 - top.at < 60)) ? top : real; }
      state.groups = groupDefs.map(g => {   // (what manager.groups_info() says: the lights that are here, and how many are on)
        const here = g.ids.filter(i => data.devices.some(d => d.id === i && !d.hidden));
        return { name: g.name, ids: [...g.ids], lights: here.length,
          on: here.filter(i => { const d = data.devices.find(x => x.id === i); return d.online && d.state.on; }).length,
          locked: here.filter(i => data.locked.includes(i)).length };
      });
      if (f) {   // (what focus.py's describe() says: the minutes left count down here too)
        const left = Math.max(1, Math.ceil((f.at - Date.now() / 1000) / 60));
        f.left = left;
        f.label = f.phase === "work" ? `Focus · ${left} min left` + (f.rounds > 1 ? ` · round ${f.round} of ${f.rounds}` : "") : `Break · ${left} min left`;
        f.text = f.phase === "break" ? "Your lights go back to your work light when it's over."
          : f.round >= f.rounds ? "Then your lights go back to how they were." : `Then a break of ${f.rest} minutes: your lights turn soft green.`;
      }
      const b = state.breathe;
      if (b) {   // (what breathe.py's describe() says: the step changes with the clock here too; Done for a few seconds at the end)
        const P = { calm: ["Calm", 4, 0, 6, 0], box: ["Box", 4, 4, 4, 4], "478": ["4-7-8", 4, 7, 8, 0] }[b.pattern], cycle = P[1] + P[2] + P[3] + P[4];
        const age = Date.now() / 1000 - b.started, end = b.breaths * cycle - P[4];
        if (age >= end + 3 + 8) data.breathe = state.breathe = null;
        else if (age >= end + 3) Object.assign(b, { phase: "done", label: "Done", text: "Your lights are back as they were." });
        else {
          const i = Math.min(Math.floor(age / cycle), b.breaths - 1), t = age - i * cycle;
          b.phase = age < 0 ? "ready" : age >= end ? "back" : t < P[1] ? "in" : t < P[1] + P[2] ? "hold" : t < P[1] + P[2] + P[3] ? "out" : "rest";
          b.label = { ready: "Get ready", in: "Breathe in", hold: "Hold", out: "Breathe out", rest: "Hold", back: "Breathe normally" }[b.phase];
          b.text = `${P[0]} · breath ${Math.max(i + 1, 1)} of ${b.breaths} · ${Math.max(1, Math.ceil((end + 3 - age) / 60))} min left`;
        }
      }
      return ok(state); },
    // your own groups, with the app's rules: 12 at most, names of 1-24 letters that differ, a light in several
    create_group: (name, ids) => grp(() => { name = groupName(name);
      if (groupDefs.length >= 12) throw new Error("You can have 12 groups at most");
      groupDefs.push({ name, ids: ticked(ids) }); data.revision++; return name; }),
    rename_group: (old, name) => grp(() => { const g = findGroup(old); name = groupName(name, g);
      g.name = name; data.revision++; }),
    set_group_lights: (name, ids) => grp(() => { const g = findGroup(name), on = ticked(ids);
      g.ids = [...on, ...g.ids.filter(i => !data.devices.some(d => d.id === i && !d.hidden))]; data.revision++; }),
    preset_uses: name => ok(usesOf(name, data.schedules.filter(x => x.enabled !== false && x.action === "preset:" + name), "preset")),
    group_uses: name => ok(usesOf(name, data.schedules.filter(x => x.enabled !== false && String(x.lights) === "group:" + name), "group")),
    delete_group: name => grp(() => { groupDefs.splice(groupDefs.indexOf(findGroup(name)), 1); data.revision++; }),
    move_group: (name, step) => grp(() => { const at = groupDefs.indexOf(findGroup(name)), [g] = groupDefs.splice(at, 1);
      groupDefs.splice(Math.max(0, Math.min(groupDefs.length, at + step)), 0, g); data.revision++; }),
    // (the lights you leave alone: a group, "all lights" and the rest skip them, as the app does; the answer is how many a group left alone)
    group_power: (name, on) => grp(() => { const g = findGroup(name), here = groupDevices(g);
      if (!here.length) throw new Error("That group has no lights right now");
      const free = here.filter(d => !data.locked.includes(d.id));
      if (!free.length) throw new Error("Every light in that group is left alone");
      for (const d of free) d.state.on = !!on; data.revision++; return here.length - free.length; }),
    group_brightness: (name, value) => grp(() => { const here = groupDevices(findGroup(name)), free = here.filter(d => !data.locked.includes(d.id));
      for (const d of free) if (d.state.on) d.state.brightness = Math.max(1, Math.min(100, value)); return here.length - free.length; }),
    // (one light's look on others, as the app does: locked ones only when named, offline ones left out, a look a light can't show becomes a plain color)
    use_look_on: (id, where, withBrightness) => {
      const fail = error => Promise.resolve({ ok: false, error });
      const src = data.devices.find(d => d.id === id);
      if (!src) return fail("That light isn't there any more");
      if (!where || typeof where !== "object" || !["all", "pc", "room", "group", "lights"].includes(where.kind)) return fail("Choose where to put the look");
      if (withBrightness !== true && withBrightness !== false) return fail("Choose on or off");
      const shown = data.devices.filter(d => !d.hidden), named = where.kind === "lights";
      let pool;
      if (where.kind === "all") pool = shown;
      else if (where.kind === "pc" || where.kind === "room") pool = shown.filter(d => (d.group === "pc") === (where.kind === "pc"));
      else if (where.kind === "group") { const g = groupDefs.find(x => String(x.name).toLowerCase() === String(where.name).trim().toLowerCase()); if (!g) return fail("There's no such group"); pool = groupDevices(g); }
      else { if (!Array.isArray(where.ids) || !where.ids.length) return fail("Choose at least one light"); pool = shown.filter(d => where.ids.includes(d.id)); if (pool.length !== new Set(where.ids).size) return fail("One of those lights is gone"); }
      pool = pool.filter(d => d.id !== id);
      if (!pool.length) return fail("There are no other lights there");
      const st = src.state, left = [], near = [], todo = [];
      for (const d of pool) {
        if (!d.online) left.push({ name: d.name, why: "offline" });
        else if (!named && data.locked.includes(d.id)) left.push({ name: d.name, why: "left alone" });
        else todo.push(d);
      }
      if (!todo.length) return fail("None of those lights can take it: " + left.slice(0, 3).map(x => `${x.name} is ${x.why}`).join(", "));
      for (const d of todo) {
        const own = ["mode", "color", "color2", "effect", "speed", "my_colors", "pulse", "native", "palette"].reduce((o, k) => (o[k] = st[k], o), {});
        if (st.mode === "effect" && st.effect === "follow") own.follow = st.follow || "";
        if (st.mode === "effect" && st.effect === "follow" && (d.id === st.follow || ((data.devices.find(x => x.id === st.follow) || {}).state || {}).follow === d.id)) {
          Object.assign(own, { mode: "color", pulse: 0 }); near.push({ name: d.name, why: "it would end up following itself" });
        }
        else if (st.mode === "native") { Object.assign(own, { mode: "color", pulse: 0 }); near.push({ name: d.name, why: "its built-in effect only runs on the same kind of light" }); }
        else if (st.mode === "effect" && st.effect === "my_keyboard" && !d.keys) { Object.assign(own, { mode: "color", pulse: 0, color: st.paint_base || "#505050" }); near.push({ name: d.name, why: "it has no keys to paint" }); }
        else if (st.mode === "effect" && st.effect === "my_keyboard") { own.paint = { ...(st.paint || {}) }; own.paint_base = st.paint_base; }
        if (withBrightness) own.brightness = st.brightness;
        Object.assign(d.state, own);
      }
      const fx = (data.effects || []).find(e => e.id === st.effect);
      const what = st.mode === "effect" ? `Look ${fx ? fx.name : "effect"}` : st.mode === "native" ? "Look built-in effect" : "Color";
      const who = where.kind === "group" ? (groupDefs.find(x => String(x.name).toLowerCase() === String(where.name).trim().toLowerCase()) || {}).name
        : where.kind === "all" ? "all lights" : where.kind === "pc" ? "PC lights" : where.kind === "room" ? "room lights"
        : todo.length === 1 ? todo[0].name : `${todo.length} lights`;
      data.revision++;
      return ok({ count: todo.length, words: `${what} from ${src.name} on ${who}`, left, near });
    },
    update: (ids, patch, named) => {
      // (like the app: your own colors for the looks are none, or 2 to 5 different #rrggbb)
      if ("my_colors" in patch) {
        const list = patch.my_colors || [];
        if (!Array.isArray(list) || list.some(c => !/^#[0-9a-f]{6}$/i.test(String(c))) || new Set(list.map(c => c.toLowerCase())).size !== list.length)
          return Promise.resolve({ ok: false, error: "Use hex colors like #ff8800" });
        if (list.length && list.length < 2) return Promise.resolve({ ok: false, error: "Pick at least 2 different colors" });
        if (list.length > 5) return Promise.resolve({ ok: false, error: "Pick up to 5 colors" });
        patch = { ...patch, my_colors: list.map(c => c.toLowerCase()) };
      }
      // (My keyboard is only for lights that have keys; the painted keys are {"pixel": "#rrggbb"}, as the app keeps them)
      let own = ids;
      if (patch.effect === "my_keyboard") own = (ids || data.devices.map(d => d.id)).filter(i => (data.devices.find(d => d.id === i) || {}).keys);
      if ("paint" in patch) {
        const clean = {};
        for (const [k, c] of Object.entries(patch.paint || {})) if (/^\d+$/.test(k) && /^#[0-9a-f]{6}$/i.test(String(c))) clean[k] = String(c).toLowerCase();
        patch = { ...patch, paint: clean };
      }
      if ("paint_base" in patch && !/^#[0-9a-f]{6}$/i.test(String(patch.paint_base))) patch = { ...patch, paint_base: "#505050" };
      // ("Same as another light": a light that would follow itself, round and round, is refused in plain words, as the app does it)
      if (patch.effect === "follow" || "follow" in patch) {
        const lit = (own || data.devices.filter(d => !d.hidden).map(d => d.id)).filter(i => named || !data.locked.includes(i));
        const after = Object.fromEntries(data.devices.map(d => [d.id, d.state]));
        for (const i of lit) if (after[i]) after[i] = { ...after[i], ...patch };
        const chose = st => (st && st.mode === "effect" && st.effect === "follow" ? st.follow || "" : "");
        const name = i => (data.devices.find(d => d.id === i) || {}).name;
        for (const i of lit) {
          let src = chose(after[i]);
          if (!src) {
            if (after[i] && after[i].mode === "effect" && after[i].effect === "follow") return Promise.resolve({ ok: false, error: "Choose a light to follow" });
            continue;
          }
          if (!after[src]) return Promise.resolve({ ok: false, error: "That light isn't there any more" });
          if (src === i) return Promise.resolve({ ok: false, error: "A light can't follow itself" });
          const seen = new Set();
          for (let cur = src; cur && !seen.has(cur); cur = chose(after[cur])) {
            seen.add(cur);
            if (chose(after[cur]) === i) return Promise.resolve({ ok: false, error: `${name(src)} already follows ${name(i)}, straight or through other lights. Choose another light, so they don't follow each other in a circle.` });
          }
        }
      }
      ids = own;
      // (and "Pulse with the music": off, or a strength from 1 to 100)
      if ("pulse" in patch) patch = { ...patch, pulse: Math.max(0, Math.min(100, Math.round(Number(patch.pulse) || 0))) };
      for (const d of data.devices) if ((!ids || ids.includes(d.id)) && (named || !data.locked.includes(d.id))) Object.assign(d.state, patch);
      if (patch.mode === "effect" && patch.effect) data.settings.recent_looks = [patch.effect, ...(data.settings.recent_looks || []).filter(x => x !== patch.effect)].slice(0, 8);
      return ok();
    },
    set_locked: (id, locked) => grp(() => { if (!data.devices.some(d => d.id === id)) throw new Error("That light isn't there any more");
      data.locked = data.locked.filter(x => x !== id); if (locked) data.locked.push(id); data.revision++; }),
    paint_keys: id => (data.devices.find(d => d.id === id) || {}).keys ? ok(paintKeys())
      : Promise.resolve({ ok: false, error: "Glowstage doesn't know the keys of that light" }),
    native_options: () => ok({ effects: wledFx, palettes: [{ id: 0, name: "Default" }, { id: 6, name: "Party" }, { id: 11, name: "Rainbow" }] }),
    apply_preset: name => { data.activePreset = name; data.settings.recent_presets = [name, ...data.settings.recent_presets.filter(n => n !== name)].slice(0, 6); data.revision++; return ok(); }, save_preset: (name, ids) => {
      const at = data.presets.findIndex(p => p.name === name); keepPreset(at);
      const lit = data.devices.filter(d => !d.hidden && (!ids || ids.includes(d.id)));
      const made = { ...(data.presets[at] || {}), name, yours: true, effects: [], colors: [...new Set(lit.map(d => d.state.color))].slice(0, 4), ids: null, lights: 0 };
      if (ids && ids.length < data.devices.filter(d => !d.hidden).length) Object.assign(made, { ids, lights: ids.length });
      if (at < 0) data.presets.push(made); else data.presets[at] = made;
      data.activePreset = name; data.revision++; return ok(); },
    delete_preset: name => { const at = data.presets.findIndex(p => p.name === name); keepPreset(at); if (at >= 0) data.presets.splice(at, 1); data.revision++; return ok(); },
    undo_preset: () => {
      const was = goneBefore; goneBefore = null;
      if (!was) return Promise.resolve({ ok: false, error: "There's no preset to bring back" });
      const at = data.presets.findIndex(p => p.name === was.preset.name);
      if (at < 0) data.presets.splice(was.at, 0, was.preset); else data.presets[at] = was.preset;
      data.revision++; return ok(was.preset.name); },
    pair_nanoleaf: () => Promise.resolve({ ok: false, error: "The panels aren't in pairing mode." }),
    add_device: () => ok(), rename: () => ok(), forget: () => ok(), set_wled_segments: () => ok(), identify: () => ok(), resize_zone: () => ok(),
    set_hidden: (id, hidden) => { const d = data.devices.find(x => x.id === id); if (d) { d.hidden = !!hidden; data.revision++; } return ok(); },
    set_nanoleaf_touch: (id, on, actions) => { const d = data.devices.find(x => x.id === id);
      if (d && d.touch) { d.touch = { on: !!on, listening: !!on && d.online, actions: { ...actions } }; data.revision++; } return ok(); },
    set_balance: (id, warmth, max) => { const d = data.devices.find(x => x.id === id);
      if (d) { d.balance = { warmth: Math.round(Math.max(-50, Math.min(50, warmth))), max: Math.round(Math.max(20, Math.min(100, max))),
        order: d.balance && d.balance.order || "RGB" }; data.revision++; } return ok(); },
    set_color_order: (id, order) => { const d = data.devices.find(x => x.id === id);
      order = String(order).toUpperCase();
      if (!["RGB", "RBG", "GRB", "GBR", "BRG", "BGR"].includes(order)) return Promise.resolve({ ok: false, error: `'${order}' isn't a color order` });
      if (d) { d.balance = { warmth: 0, max: 100, ...(d.balance || {}), order }; data.revision++; } return ok(); },
    // red, green, blue, 1.5 s each, then the light is "back as it was"
    color_test: (id, on) => { const d = data.devices.find(x => x.id === id);
      if (on && d && !d.online) return Promise.resolve({ ok: false, error: `${d.name} isn't answering` });
      if (on) colorTests[id] = Date.now(); else delete colorTests[id];
      console.info(`[mock] ${d ? d.name : id}: ${on ? "color test" : "back as it was"}`); return ok(); },
    color_test_step: id => { const t = colorTests[id], i = t ? Math.floor((Date.now() - t) / 1500) : 3;
      if (i >= 3) delete colorTests[id];
      return ok(i >= 3 ? "" : ["red", "green", "blue"][i]); },
    show_white: (id, on) => { const d = data.devices.find(x => x.id === id);
      if (on && d && !d.online) return Promise.resolve({ ok: false, error: `${d.name} isn't answering` });
      console.info(`[mock] ${d ? d.name : id}: ${on ? "plain white" : "back as it was"}`); return ok(); },
    razer_set: (on, types) => { if (on && !types.length) return Promise.resolve({ ok: false, error: "Tick at least one kind of Razer device" });
      Object.assign(data.razer, { on: !!on, types }); razerFake(); data.revision++; return ok(); },
    openrgb_restart: () => ok(), openrgb_stop: () => ok(), set_openrgb_option: () => ok(),
    steelseries_set: (on, types) => { Object.assign(data.steelseries, { on: !!on, types: [...types] }); steelFake(); data.revision++; return ok(); },
    remember_color: c => { const l = data.settings.recent_colors; data.settings.recent_colors = [c.toLowerCase(), ...l.filter(x => x !== c.toLowerCase())].slice(0, 8); data.revision++; return ok(); },
    list_displays: () => { const cur = data.settings.screen_display || ""; return ok({ count: 2, current: cur,
      options: [{ id: "", name: "Main display", primary: true }, { id: "\\\\.\\DISPLAY2", name: "Right display · 2560 × 1440", primary: false },
        { id: "auto", name: "Where the game or video is", primary: false }],
      using: cur === "\\\\.\\DISPLAY2" ? { id: cur, name: "Right display · 2560 × 1440" } : { id: "\\\\.\\DISPLAY1", name: "Main display" },
      note: "" }); },
    weather_search: q => ok(/utrecht/i.test(q)
      ? [{ name: "Utrecht", region: "Utrecht", country: "The Netherlands", lat: 52.09, lon: 5.12, label: "Utrecht, The Netherlands" },
         { name: "Utrecht", region: "KwaZulu-Natal", country: "South Africa", lat: -27.66, lon: 30.32, label: "Utrecht, KwaZulu-Natal, South Africa" }] : []),
    set_weather_place: p => { data.settings.weather_place = { name: p.name, lat: p.lat, lon: p.lon };
      Object.assign(data.weather, { place: p.name, chosen: true }); data.revision++; return ok(data.weather); },
    set_setting: (k, v) => {
      if (/^signal_keys_/.test(k) && v) {     // (the real call refuses a key another signal has)
        const other = Object.keys(data.settings).find(o => o !== k && /^signal_keys_/.test(o) && data.settings[o] === v);
        if (other) return Promise.resolve({ ok: false, error: "That key already shows another signal: choose another key or No key there first" });
      }
      data.settings[k] = k === "idle_dim" || k === "idle_dim_level" || k === "battery_level" || k === "battery_low" ? Number(v) : v;   // (the lists give texts; the real call saves numbers)
      if (k === "auto_update" && v && data.update && !data.updating.ready)   // the quiet download
        setTimeout(() => { data.updating.ready = data.update.version; data.revision++; }, 1500);
      if (k.startsWith("signal_keys")) data.signalKeys.on = !!data.settings.signal_keys;
      if (k.startsWith("lock_keys")) Object.assign(data.lockKeys, { on: !!data.settings.lock_keys, which: data.settings.lock_keys_which, color: data.settings.lock_keys_color });
      if (k === "show_calmer_night") Object.assign(data.showCalm, { on: !!v, active: !!(v && data.quietHours.on && data.quietHours.active), until: v && data.quietHours.on && data.quietHours.active ? data.quietHours.hours[1] : "" });
      if (k === "timer_keys") data.timerKeys.on = !!v;
      if (k === "hotkey_keys_glow") data.hotkeyGlow.on = !!v;
      if (k.startsWith("game_keys")) Object.assign(data.gameKeys, { on: !!data.settings.game_keys, more: data.settings.game_keys_more, color: data.settings.game_keys_color });
      if (k === "newyear_countdown") Object.assign(data.newYear, { on: !!v, text: v ? "Starts at 23:59:50 on 31 December 2026." : "" });
      if (k.startsWith("volume_")) Object.assign(data.volumeKeys, { on: !!data.settings.volume_keys, color: data.settings.volume_color });
      if (k.startsWith("mic_mute")) Object.assign(data.micMute, { key: data.settings.mic_mute_key, light: data.settings.mic_mute_light, call: !!data.settings.mic_mute_call, color: data.settings.mic_mute_color });
      if (k.startsWith("battery")) batteryMock();
      if (k.startsWith("net_watch")) netWatchMock();
      if (k.startsWith("rain_watch")) rainWatchMock();
      if (k.startsWith("air_watch")) airWatchMock();
      if (k.startsWith("busy_")) busyMock();
      if (k.startsWith("attention")) Object.assign(data.attention, { on: !!data.settings.attention, lights: data.settings.attention_lights, color: data.settings.attention_color,
        glow: !!data.settings.attention_glow, glowLight: data.settings.attention_glow_light, fullScreen: data.settings.attention_full_screen !== false });
      data.revision++; return ok();
    },
    stop_automation: () => { data.auto = null; data.revision++; return ok(); },
    pause_automatic: minutes => { const now = Date.now() / 1000, d = new Date();
      if (minutes === "tomorrow") { d.setDate(d.getDate() + (d.getHours() >= 6 ? 1 : 0)); d.setHours(6, 0, 0, 0); }
      data.autoPaused = minutes === "tomorrow" ? d.getTime() / 1000 : now + minutes * 60; data.auto = null; data.revision++; return ok(data.autoPaused); },
    resume_automatic: () => { data.autoPaused = 0; data.revision++; return ok(); },
    set_night_limit: (on, from, to, max) => { Object.assign(data.night, { on, from, to, max }); data.revision++; return ok(); },
    set_quiet_hours: (on, from, to, baby, scripts, same) => {
      const q = data.quietHours, hours = same && data.night.on ? [data.night.from, data.night.to] : [from, to];
      Object.assign(q, { on, from, to, baby, scripts, same_as_night: same, hours, active: !!on, nightOn: data.night.on, nightHours: [data.night.from, data.night.to] });
      Object.assign(data.showCalm, { quietOn: !!on, active: !!(on && data.showCalm.on && q.active), until: on && data.showCalm.on && q.active ? hours[1] : "" });
      data.revision++; return ok(); },
    set_ok_to_wake: (on, light, bed, wake, days, dim, minutes) => {
      if (on && !light) return Promise.resolve({ ok: false, error: "Choose the light first" });
      if (!(days || []).length) return Promise.resolve({ ok: false, error: "Choose at least one day" });
      Object.assign(data.okToWake, { on, light, bed, wake, days, dim, minutes, text: on ? `Starts at ${bed} tonight.` : "" });
      data.revision++; return ok(); },
    set_break_reminders: (look, stand, water, lights) => {
      const what = { look: "look at something far away for 20 seconds", stand: "stand up and move around", water: "drink some water" };
      for (const k of data.breakReminders.kinds) {
        const v = { look, stand, water }[k.key];
        if (!v || !k.choices.includes(v.every)) return Promise.resolve({ ok: false, error: "Choose one of the intervals offered" });
        Object.assign(k, { on: !!v.on, every: v.every, hint: `Every ${v.every} minutes at the PC: ${what[k.key]}.` });
      }
      Object.assign(data.breakReminders, { lights: lights || "", on: data.breakReminders.kinds.some(k => k.on) });
      data.revision++; return ok(); },
    try_break_reminder: kind => {
      if (!data.breakReminders.kinds.some(k => k.key === kind)) return Promise.resolve({ ok: false, error: "Choose one of the reminders" });
      return ok(); },
    try_ok_to_wake: () => {
      if (!data.okToWake.light) return Promise.resolve({ ok: false, error: "Choose the light first" });
      const end = () => { Object.assign(data.okToWake, { phase: "", trial: false }); data.revision++; };
      Object.assign(data.okToWake, { phase: "amber", trial: true, text: `Showing amber, then ${data.settings.colorblind_signals ? "blue" : "green"}: this is what the lamp does.` }); data.revision++;
      setTimeout(() => { data.okToWake.phase = "green"; data.revision++; }, 5000);
      setTimeout(end, 14000); return ok(); },
    stop_ok_to_wake: () => { Object.assign(data.okToWake, { phase: "", trial: false }); data.revision++; return ok(); },
    set_presence: (on, lights, groups, when, at, off) => {
      if (lights === "groups" && !(groups || []).length) return Promise.resolve({ ok: false, error: "Choose at least one group" });
      Object.assign(data.presence, { on, lights, groups: lights === "groups" ? groups : [], when, at, off });
      data.presence.plan = { on: when === "sunset" ? "16:31" : at, off, day: "tonight", changes: 2 };
      data.revision++; return ok(); },
    stop_presence: () => { data.presence.on = false; data.revision++; return ok(); },
    skip_night_limit: () => { data.night.active = false; data.revision++; return ok(); },
    start_countdown: (minutes, label) => {      // (countdown.py: 1 to 180 minutes, a label of up to 30 characters, 3 at most)
      const n = typeof minutes === "number" && Number.isInteger(minutes) ? minutes : 0, text = String(label || "").trim().replace(/\s+/g, " ");
      if (n < 1 || n > 180) return Promise.resolve({ ok: false, error: "Choose between 1 and 180 minutes" });
      if (text.length > 30) return Promise.resolve({ ok: false, error: "A label can be up to 30 characters" });
      const cd = data.countdown || (data.countdown = { items: [], serial: 0 });
      if (cd.items.length >= 3) return Promise.resolve({ ok: false, error: "3 countdowns are running already: stop one first" });
      cd.items.push({ id: ++cd.serial, label: text, minutes: n, end: Date.now() / 1000 + n * 60, ringSince: 0 });
      data.revision++; return Promise.resolve({ ok: true, result: { id: cd.serial } }); },
    stop_countdown: id => { const cd = data.countdown; if (cd) { cd.items = id == null ? [] : cd.items.filter(c => c.id !== id); if (!cd.items.length) data.countdown = null; } data.revision++; return ok(); },
    done_countdown: id => { const cd = data.countdown; if (cd) { cd.items = cd.items.filter(c => !c.ringSince || (id != null && c.id !== id)); if (!cd.items.length) data.countdown = null; } data.revision++; return ok(); },
    start_sleep_timer: minutes => { const now = Date.now() / 1000; data.sleep = { started: now, until: now + minutes * 60, lights: 7 }; return ok(); },
    cancel_sleep_timer: () => { data.sleep = null; return ok(); },
    set_busy: minutes => {       // (busy.py: no time, or 1 to 480 whole minutes; a light has to be chosen)
      const n = minutes === null || minutes === undefined ? null : minutes;
      if (n !== null && (typeof n !== "number" || !Number.isInteger(n) || n < 1 || n > 480)) return Promise.resolve({ ok: false, error: "Choose between 1 and 480 minutes" });
      if (!data.settings.busy_light) return Promise.resolve({ ok: false, error: "Choose a light for busy first (Setup, Automatic)" });
      busySaid.said = "busy"; busySaid.until = n ? Date.now() / 1000 + n * 60 : 0; busyMock(); data.revision++;
      return Promise.resolve({ ok: true, result: { text: data.busy.text } }); },
    set_free: () => {
      if (!data.settings.busy_light) return Promise.resolve({ ok: false, error: "Choose a light for busy first (Setup, Automatic)" });
      busySaid.said = "free"; busySaid.until = 0; busyMock(); data.revision++;
      return Promise.resolve({ ok: true, result: { text: data.busy.text } }); },
    start_cycle: (names, minutes, shuffle) => { if (names.length < 2) return Promise.resolve({ ok: false, error: "Choose at least two presets" });
      data.activePreset = names[0]; data.cycle = { names, minutes, shuffle, now: names[0], next: names[1], at: Date.now() / 1000 + minutes * 60 };
      data.settings.cycle_last = { names, minutes, shuffle }; data.revision++; return ok(); },
    stop_cycle: () => { data.cycle = null; data.revision++; return ok(); },
    start_focus: (work, rest, rounds, look) => { const now = Date.now() / 1000;
      data.focus = { phase: "work", round: 1, rounds, work, rest, look, at: now + work * 60 };
      if (look) data.activePreset = look;
      data.settings.focus_last = { work, rest, rounds, look }; data.revision++; return ok(); },
    skip_focus: () => { const f = data.focus; if (!f) return ok(); const now = Date.now() / 1000;
      if (f.phase === "work") { if (f.round >= f.rounds) data.focus = null; else { f.phase = "break"; f.at = now + f.rest * 60; } }
      else { f.phase = "work"; f.round++; f.at = now + f.work * 60; }
      data.revision++; return ok(); },
    stop_focus: () => { data.focus = null; data.revision++; return ok(); },
    start_breathe: (pattern, minutes, color, group) => { const cycle = { calm: 10, box: 16, "478": 19 }[pattern] || 10;
      data.breathe = { pattern, minutes, color: color || "teal", group: group || "", started: Date.now() / 1000 + 3, breaths: Math.max(1, Math.round(minutes * 60 / cycle)) };
      data.settings.breathe_last = { pattern, minutes, color: color || "teal", group: group || "" }; data.revision++; return ok(); },
    stop_breathe: () => { data.breathe = null; data.revision++; return ok(); },
    try_newyear: () => { const end = () => { data.newYear.phase = ""; data.newYear.trial = false; data.revision++; };
      Object.assign(data.newYear, { phase: "count", trial: true, text: "Counting down to the new year." }); data.revision++;
      setTimeout(() => { Object.assign(data.newYear, { phase: "show", text: "Fireworks, for a trial." }); data.revision++; }, 10000);
      setTimeout(end, 40000); return ok(); },
    stop_newyear: () => { data.newYear.phase = ""; data.newYear.trial = false; data.revision++; return ok(); },
    cancel_wake: () => { data.wake = null; return ok(); },
    whats_new_seen: () => { data.whatsNew = null; return ok(); },
    restarted_seen: () => { data.restartedAfter = null; return ok(); },
    change_log: () => ok(CHANGES()),
    automatic_overview: () => ok(AUTOMATIC()),
    automatic_switch: automaticSwitch,
    upcoming: () => ok(UPCOMING()),
    undo: () => ok(),
    undo_to: () => ok(),
    redo: () => ok(),
    rename_preset: (o, n) => { const p = data.presets.find(x => x.name === o); if (p && n !== o) { p.name = n; p.yours = true; } data.revision++; return ok(); },
    move_preset: (name, step) => { const i = data.presets.findIndex(x => x.name === name); const [p] = data.presets.splice(i, 1);
      data.presets.splice(Math.max(0, Math.min(data.presets.length, i + step)), 0, p); data.revision++; return ok(); },
    preset_command: name => data.presets.some(p => p.name === name) ? ok(`"C:\\Program Files\\Glowstage\\Glowstage.exe" --preset "${name}"`) : Promise.resolve({ ok: false, error: "There's no such preset" }),
    preset_shortcut: name => data.presets.some(p => p.name === name) ? ok(`Glowstage \u2013 ${name}`) : Promise.resolve({ ok: false, error: "There's no such preset" }),
    preset_code: name => { if (!data.presets.some(p => p.name === name)) return Promise.resolve({ ok: false, error: "There's no such preset" }); return ok("GLOWSTAGE1:eJyrVkrOSSwuVrJSKkrNK0lNVrJSSs7PSylNLlHSUcpLzU0syczPAwBvsA0H"); },
    preview_code: code => /GLOWSTAGE1:[A-Za-z0-9_-]{8,}/.test(code || "") ? ok({ name: data.presets.some(p => p.name === "Sunset pair") ? "Sunset pair 2" : "Sunset pair",
      groups: { pc: [{ w: 1, off: false, mode: "color", color: "#ff5a00", color2: "#00e5ff", effect: null }],
        room: [{ w: 2, off: false, mode: "color", color: "#ff3b5c", color2: "#00e5ff", effect: null }, { w: 1, off: false, mode: "effect", color: "#2b6bff", color2: "#00e5ff", effect: "aurora" }] },
      lights: 5, of: 8, fallback: 0 }) : Promise.resolve({ ok: false, error: "That isn't a Glowstage preset code" }),
    add_preset_from_code: (code, name) => { const n = name || "Sunset pair"; if (data.presets.some(p => p.name === n)) return Promise.resolve({ ok: false, error: `There's already a preset called ${n}` });
      data.presets.push({ name: n, yours: true, effects: ["aurora"], colors: ["#ff5a00", "#ff3b5c"], lights: 5, ids: data.devices.slice(0, 5).map(d => d.id) }); data.revision++; return ok(n); },
    // Import Hue scenes: what huescenes.listing gives (scenes with their colors, rooms and the lights Glowstage hasn't), and the names the presets get.
    hue_scenes: () => {
      if (HUE === "down") return Promise.resolve({ ok: false, error: "Couldn't reach the Hue bridge at 192.168.1.41. Check that it's on and on the same network." });
      if (HUE === "none") return ok({ scenes: [], problems: [] });
      const mk = (id, name, room, colors, lights, extra = {}) => ({ id: "hue:001788|" + id, name, room, kind: room ? "Room" : "", bridge: "",
        preset: room ? `${name} (${room})` : name, renamed: false, colors, lights, off: false, skipped: [], ...extra });
      return ok({ scenes: [
        mk("a1", "Relax", "Living room", ["#ff9631", "#ffab60"], 3),
        mk("a2", "Concentrate", "Office", ["#fff9ff"], 1),
        mk("a3", "Nightlight", "Bedroom", ["#ff9631"], 1, { skipped: ["Bed lamp", "Hall spot"] }),
        mk("a4", "Savanna sunset", "Living room", ["#ff4300", "#ff9631", "#76a1ff", "#c11fd6"], 3),
        mk("a5", "Relax", "Living room", ["#ff9631"], 1, { preset: "Relax (Living room) 2", renamed: true }),
        mk("a6", "Gone for the night", "", [], 0, { skipped: ["Hall spot"] })], problems: [] });
    },
    import_hue_scenes: ids => {
      if (!Array.isArray(ids) || !ids.length) return Promise.resolve({ ok: false, error: "Tick at least one scene" });
      const known = { a1: "Relax (Living room)", a2: "Concentrate (Office)", a3: "Nightlight (Bedroom)", a4: "Savanna sunset (Living room)", a5: "Relax (Living room) 2" };
      const names = ids.map(id => known[String(id).split("|")[1]]).filter(Boolean);
      if (!names.length) return Promise.resolve({ ok: false, error: "A scene you ticked has none of the lights Glowstage has" });
      names.forEach(n => { if (!data.presets.some(p => p.name === n)) data.presets.push({ name: n, yours: true, effects: [], colors: ["#ff9631"], lights: 2, ids: data.devices.slice(0, 2).map(d => d.id) }); });
      data.revision++; return ok({ names });
    },
    duplicate_preset: name => { const i = data.presets.findIndex(x => x.name === name); let n = `${name} copy`, k = 2;
      while (data.presets.some(x => x.name === n)) n = `${name} copy ${k++}`;
      data.presets.splice(i + 1, 0, { ...data.presets[i], name: n, yours: true }); data.revision++; return ok(n); },
    nudge_brightness: delta => { for (const d of data.devices) if (d.state.on && !data.locked.includes(d.id)) d.state.brightness = Math.max(1, Math.min(100, d.state.brightness + delta));
      data.revision++; return ok(); },
    diagnostics: () => ok("Glowstage 0.9.10 (app) on Windows 11 (build 26300)\nLights: 8 (7 answering)\n- Commander Core (openrgb, pc, 32 LEDs): answering\n- Graphics card (asrock_gpu, pc, 80 LEDs): answering\n- Shapes (nanoleaf, room, 9 LEDs): not answering: Not responding\nOpenRGB: running\nAutomatic: games preset:Gaming, videos off, music off, away off, apps 1, CS2 off\nAlso: phone remote off, hotkeys off (16 keys set), schedules 2, sound Headphones (WH-1000XM4)\nLast warnings in the log:\n2026-11-27 14:18:53,884 WARNING glowstage.manager: Shapes: Not responding"),
    report_problem: () => ok(),
    setup_check_start: () => { check.t0 = Date.now(); return ok(); },
    setup_check_state: () => {
      const rows = check.rows(), shown = Math.min(rows.length, Math.floor((Date.now() - check.t0) / 350));
      const done = shown >= rows.length;
      const out = rows.map((r, i) => i < shown ? r : { id: r.id, title: r.title, level: "pending", word: "Checking", text: "Checking…", details: [], action: null, tip: "" });
      const counts = { ok: 0, warn: 0, bad: 0, unknown: 0 };
      if (done) rows.forEach(r => counts[r.level]++);
      return ok({ running: !done, rows: out, counts, text: done ? "Glowstage 0.9.9 setup check, 2026-11-29 14:03\n" + [...rows].sort((a, b) => { const k = r => { const i = ["bad", "warn", "unknown"].indexOf(r.level); return i < 0 ? 3 : i; }; return k(a) - k(b); }).map(r => `[${r.word}] ${r.title}: ${r.text}` + r.details.map(d => `\n    - ${d}`).join("") + (r.tip ? `\n    What to do: ${r.tip}` : r.action ? `\n    What to do: ${r.action.label}` : "")).join("\n") : "" });
    },
    setup_check_do: name => { check.fixed.add(name); return ok(); },
    list_backups: () => ok(/[?&]nobackups\b/.test(location.search) ? [] : [
      { file: "config-2026-11-27-141203-before.json", saved: "2026-11-27T14:09", before: true, ok: true, presets: 39, lights: 13 },
      { file: "config-2026-11-26.json", saved: "2026-11-26T23:41", before: false, ok: true, presets: 39, lights: 13 },
      { file: "config-2026-11-25.json", saved: "2026-11-25T22:17", before: false, ok: true, presets: 37, lights: 13 },
      { file: "config-2026-11-21.json", saved: "2026-11-21T19:02", before: false, ok: true, presets: 36, lights: 12 }]),
    restore_backup: () => ok(),
    export_settings: () => ok("Glowstage settings 2026-11-27.json"),
    pick_settings_file: () => ok({ file: "Glowstage settings 2026-11-20.json", saved: "2026-11-20T18:30", before: false, ok: true, presets: 31, lights: 11 }),
    load_settings_file: () => ok(),
    colors_from_wallpaper: () => window.pywebview.api.colors_from_picture().then(r => ({ ...r, result: { ...r.result, name: "My wallpaper" } })),
    start_wallpaper_follow: () => { data.wallpaper = { since: Date.now() / 1000 }; data.revision++; return ok(); },
    stop_wallpaper_follow: () => { data.wallpaper = null; data.revision++; return ok(); },
    pick_picture: () => ok("C:\\Users\\You\\Pictures\\sunset_over_the_bay.jpg"),
    colors_from_picture: () => {
      const colors = ["#ff5a1f", "#ff2e63", "#c11fd6", "#3b5bff", "#1fd2c8"];
      spreadOverLights(colors);
      const svg = "<svg xmlns='http://www.w3.org/2000/svg' width='240' height='160'><defs><linearGradient id='g' x1='0' x2='1'><stop offset='0' stop-color='#ff5a1f'/><stop offset='.35' stop-color='#ff2e63'/><stop offset='.65' stop-color='#c11fd6'/><stop offset='1' stop-color='#1fd2c8'/></linearGradient></defs><rect width='240' height='160' fill='url(#g)'/></svg>";
      return ok({ colors, name: "Sunset over the bay", thumb: "data:image/svg+xml," + encodeURIComponent(svg) });
    },
    // Paste colors: a small copy of palette_text.py's rules (hex, rgb(), hsl(), coolors.co links), so the preview works in a browser.
    read_palette_text: (text, limit = 5, least = 1) => ok(readPaletteText(text, limit, least)),
    colors_from_text: text => {
      const found = readPaletteText(text, 5, 1);
      if (found.problem) return Promise.resolve({ ok: false, error: found.problem });
      spreadOverLights(found.colors);
      return ok({ colors: found.colors, name: "Pasted colors", thumb: "", note: found.note });
    },
    remote_set: on => { data.remote = { on, url: on ? "http://192.168.178.23:52341/?k=q7Jd0aXv3K_bS9mPwE2yTg" : "", error: "",
      api: on ? "http://192.168.178.23:52341/do" : "", key: on ? "q7Jd0aXv3K_bS9mPwE2yTg" : "" }; data.revision++; return ok(); },
    remote_new_link: () => { data.remote = { ...data.remote, url: data.remote.url.replace(/k=.*/, "k=" + Math.random().toString(36).slice(2, 24)) }; data.revision++; return ok(); },
    remote_qr: () => ok(window.SAMPLE_QR || ""),
    install_update: () => {
      if (data.updating.ready) { Object.assign(data.updating, { state: "installing", progress: 1, message: "Installing: Glowstage restarts in a moment…" }); return ok(); }
      let p = 0;
      const tick = () => { p += 0.12; Object.assign(data.updating, p < 1
        ? { state: "downloading", progress: p, message: `Getting the new version… ${Math.round(p * 56)} of 56 MB` }
        : { state: "installing", progress: 1, message: "Installing: Glowstage restarts in a moment…" }); if (p < 1) setTimeout(tick, 400); };
      tick(); return ok();
    },
    obs_set: (on, port, when) => { port = Number(port);
      if (!(port >= 1 && port <= 65535)) return Promise.resolve({ ok: false, error: "The port is a number from 1 to 65535" });
      Object.assign(data.obs, { on: !!on, port, when }); obsFake(); data.revision++; return ok(); },
    obs_set_password: pw => { if (!pw) return Promise.resolve({ ok: false, error: "Type the password OBS has" });
      data.obs.hasPassword = true; obsFake(); data.revision++; return ok(); },
    obs_set_scenes: scenes => { data.settings.obs_scenes = { ...scenes }; data.revision++; return ok(); },
    mqtt_set: (on, host, port, user, tls, base) => { port = Number(port); host = String(host || "").trim();
      if (on && !host) return Promise.resolve({ ok: false, error: "Type the broker's address first" });
      if (!(port >= 1 && port <= 65535)) return Promise.resolve({ ok: false, error: "The port is a number from 1 to 65535" });
      Object.assign(data.mqtt, { on: !!on, host, port, user, tls: !!tls, base }); mqttFake(); data.revision++; return ok(); },
    mqtt_set_password: pw => { if (!pw) return Promise.resolve({ ok: false, error: "Type the password the broker has" });
      data.mqtt.hasPassword = true; data.revision++; return ok(); },
    mqtt_clear_password: () => { data.mqtt.hasPassword = false; data.revision++; return ok(); },
    mqtt_test: () => ok(/[?&]mqttwrong/.test(location.search) ? { ok: false, text: "The broker didn't accept the username or password" }
      : /[?&]mqttdown/.test(location.search) ? { ok: false, text: "Can't reach the broker" } : { ok: true, text: "The broker answered and accepted Glowstage" }),
    obs_clear_password: () => { data.obs.hasPassword = false; obsFake(); data.revision++; return ok(); },
    games_connect: () => { Object.assign(data.games.cs2, { connected: true }); data.revision++; return ok(); },
    games_racing: (on, forza, f1, gauge, gt7) => { gt7 = String(gt7 === undefined || gt7 === null ? data.games.racing.gt7Address : gt7).trim();
      if (gt7 && !/^(10\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[01])\.\d{1,3}|192\.168\.\d{1,3})\.\d{1,3}$/.test(gt7)) return Promise.resolve({ ok: false, error: "Type your PlayStation's address as four numbers, like 192.168.1.20 (it starts with 10, 172.16 to 172.31 or 192.168)" }); forza = Number(forza); f1 = Number(f1); gauge = Number(gauge || data.games.racing.outgaugePort);
      if (![forza, f1, gauge].every(p => p >= 1024 && p <= 65535)) return Promise.resolve({ ok: false, error: "A port is a number from 1024 to 65535" });
      if (new Set([forza, f1, gauge]).size < 3) return Promise.resolve({ ok: false, error: "Forza, F1 and OutGauge need three different ports" });
      const here = /[?&]racing\b/.test(location.search);
      Object.assign(data.games.racing, { on: !!on, gt7Address: gt7, forzaPort: forza, f1Port: f1, outgaugePort: gauge, receiving: !!on && here, inRace: !!on && here });
      data.revision++; return ok(); },
    games_elite: on => { Object.assign(data.games.elite, { on: !!on, running: !!on && /[?&]elite\b/.test(location.search), where: !!on && /[?&]elite\b/.test(location.search) ? "in supercruise" : "" }); data.revision++; return ok(); },
    games_lol: on => { Object.assign(data.games.lol, { on: !!on, receiving: !!on && /[?&]lol\b/.test(location.search), inMatch: !!on && /[?&]lol\b/.test(location.search) }); data.revision++; return ok(); },
    games_wt: (on, port, name) => {
      port = Number(port) || 8111;
      if (port < 1024 || port > 65535) return Promise.resolve({ ok: false, error: "A port is a number from 1024 to 65535" });
      const here = /[?&]wt\b/.test(location.search);
      Object.assign(data.games.wt, { on: !!on, port, name: String(name || "").trim(), receiving: !!on && here, inGame: !!on && here, inVehicle: !!on && here });
      data.revision++; return ok(); },
    games_dota_connect: () => { Object.assign(data.games.dota, { connected: true }); data.revision++; return ok(); },
    games_dota_disconnect: () => { Object.assign(data.games.dota, { connected: false, receiving: false, inMatch: false }); data.revision++; return ok(); },
    games_rl_connect: () => { Object.assign(data.games.rl, { connected: true, fileThere: true }); data.revision++; return ok(); },
    games_rl_disconnect: () => { Object.assign(data.games.rl, { connected: false, fileThere: false, receiving: false, inMatch: false }); data.revision++; return ok(); },
    games_disconnect: () => { Object.assign(data.games.cs2, { connected: false, receiving: false, inMatch: false }); data.revision++; return ok(); },
    get_live: () => ok(live()),
    set_stage: (id, span) => {
      if (span) data.stage[id] = { start: span[0], end: span[1], layer: span[2], custom: true };
      else data.stage[id] = { ...STAGE_AUTO[id] };      // (back where Glowstage puts it)
      data.revision++;
      return ok();
    },
    support_answer: () => ok(),
    // "Check for updates" (Setup → App): looks for a moment; ?lookfound finds a newer version, ?lookfail can't look
    retry_lights: () => new Promise(done => setTimeout(() => done({ ok: true, result: null }), 600)),
    check_online: () => { data.looking = true;
      setTimeout(() => { data.looking = false;
        if (/[?&]lookfound\b/.test(location.search)) { data.update = { version: "0.9.19", url: "https://github.com/example/glowstage/releases/tag/v0.9.19" }; data.revision++; }
      }, 900);
      return ok(); },
    online_check_state: () => ok({ looking: !!data.looking, failed: !data.looking && /[?&]lookfail\b/.test(location.search), version: data.update ? data.update.version : "" }),
    set_schedules: items => { data.schedules = items; data.revision++; return ok(); },
    // Ctrl+K "at 21:00 cozy": a once entry for that date, and Undo takes it away (manager.add_once_schedule: up to a week ahead)
    schedule_once: (when, action, lights) => {
      const m = /^(\d{4}-\d\d-\d\d)T(\d\d:\d\d)$/.exec(String(when));
      const at = m && new Date(when), now = new Date(), minute = new Date(Math.floor(now.getTime() / 60000) * 60000);
      if (!at || isNaN(at)) return Promise.resolve({ ok: false, error: "Say when as a date and a time, like 2026-12-01T21:00" });
      if (at <= minute) return Promise.resolve({ ok: false, error: "That time has already passed" });
      if (at - minute > 7 * 864e5) return Promise.resolve({ ok: false, error: "That's more than 7 days away. Use Setup, Schedule for a date further ahead" });
      if (String(action).startsWith("preset:") && !data.presets.some(p => p.name === action.slice(7))) return Promise.resolve({ ok: false, error: "There's no preset called " + action.slice(7) });
      const entry = { time: m[2], days: [0, 1, 2, 3, 4, 5, 6], action, enabled: true, date: m[1] };
      if (lights && lights !== "all" && (action === "on" || action === "off")) entry.lights = lights;
      data.schedules = [...data.schedules, entry].sort((a, b) => a.time.localeCompare(b.time));
      data.revision++;
      return Promise.resolve({ ok: true, result: { entry } });
    },
    unschedule_once: entry => {
      const i = data.schedules.findIndex(s => s.date === entry.date && s.time === entry.time && s.action === entry.action && !s.ran);
      if (i < 0) return Promise.resolve({ ok: false, error: "That schedule is already gone, so nothing was removed. Look at the list in Setup" });
      data.schedules.splice(i, 1); data.revision++;
      return Promise.resolve({ ok: true });
    },
    // skip the next time of an entry (the entry goes along; the real app finds it again when the list changed)
    skip_next_schedule: (i, entry) => {
      const s = data.schedules[i];
      if (!s || s.time !== entry.time || s.action !== entry.action) return Promise.resolve({ ok: false, error: "The schedule changed, so nothing was skipped. Look at the list again." });
      if (s.enabled === false) return Promise.resolve({ ok: false, error: "This entry is switched off, so it doesn't run anyway. Switch it on first." });
      data.revision++;
      if (/^\d{4}-/.test(s.date || "")) { s.enabled = false; return ok({ paused: true }); }
      s.skip = mockDay(1);
      return ok({ skip: s.skip });
    },
    unskip_schedule: (i, entry) => { const s = data.schedules[i]; if (s && s.time === entry.time && s.action === entry.action) { delete s.skip; data.revision++; } return ok(); },
    set_app_looks: items => { data.appLooks = items; data.revision++; return ok(); },
    open_apps: () => ok([{ exe: "obs64.exe", name: "OBS Studio" }, { exe: "photoshop.exe", name: "Adobe Photoshop 2025" },
      { exe: "spotify.exe", name: "Spotify" }, { exe: "code.exe", name: "Visual Studio Code" }]),
    set_show_excluded: ids => { data.showExcluded = ids; data.revision++; return ok(); },
    set_show_colors: list => {
      const hex = /^#[0-9a-f]{6}$/i, clean = [...new Set((list || []).map(c => String(c).toLowerCase()))];
      if (clean.length && !clean.every(c => hex.test(c))) return Promise.resolve({ ok: false, error: "Use hex colors like #ff8800" });
      if (clean.length && clean.length < 2) return Promise.resolve({ ok: false, error: "Pick at least 2 different colors" });
      if (clean.length > 5) return Promise.resolve({ ok: false, error: "Pick up to 5 colors" });
      data.settings.show_colors = clean;
      data.settings.show_colors_source = clean.length ? "mine" : "music";
      showColorsMock();
      return ok();
    },
    set_show_colors_source: source => {
      if (!["music", "mine", "album"].includes(source)) return Promise.resolve({ ok: false, error: "Choose the colors from the list" });
      if (source === "mine" && data.settings.show_colors.length < 2) return Promise.resolve({ ok: false, error: "Pick your colors first" });
      if (source === "music") data.settings.show_colors = [];
      data.settings.show_colors_source = source;
      showColorsMock();
      return ok();
    },
    set_show_sync: ms => { data.audio.sync = ms === null ? { ms: data.audio.source && !data.audio.app ? 0 : 200, auto: true } : { ms, auto: false }; return ok(); },
    // Sound alerts (add ?soundalerts to start with them on).
    sound_alert_inputs: () => ok({ inputs: fakeMics.map(m => ({ ...m })) }),
    set_sound_alerts: patch => {
      const sa = data.soundAlerts;
      if ("on" in patch) { sa.on = !!patch.on; sa.listening = sa.on; }
      if ("mic" in patch) sa.mic = patch.mic;
      if ("lights" in patch) sa.lights = patch.lights;
      for (const [key, one] of Object.entries(patch.kinds || {})) Object.assign(sa.kinds.find(k => k.key === key) || {}, one, "lights" in one ? { lightsGone: false } : {});
      data.revision++; return ok();
    },
    test_sound_alert: () => ok(1),
    // Clap twice to switch the lights (add ?clap to start with it on). A test pretends to hear two claps a moment after it starts.
    set_clap: patch => {
      const c = data.clap;
      if ("on" in patch) { c.on = !!patch.on; c.listening = c.on || c.testing; }
      if ("lights" in patch) {
        if (!["room", "all"].includes(patch.lights) && !(c.groups || []).some(g => "group:" + g === patch.lights)) return Promise.resolve({ ok: false, error: "Choose which lights from the list" });
        c.lights = patch.lights;
      }
      if ("test" in patch) {
        c.testing = !!patch.test; c.listening = c.on || c.testing;
        if (c.testing) setTimeout(() => { c.heard = { at: new Date().toTimeString().slice(0, 5), recent: true }; data.revision++;
          setTimeout(() => { if (c.heard) c.heard.recent = false; data.revision++; }, 6000); }, 2500);
      }
      data.revision++; return ok();
    },
    // A couple of fake microphones (add ?mic to start on the default one, ?mic&missing for one that isn't there).
    show_inputs: () => ok({ inputs: fakeMics.map(m => ({ ...m })), input: data.audio.source, appsOk,
      apps: appsOk ? fakeApps.filter(a => a.playing || data.audio.source === `app:${a.exe}`).map(a => ({ ...a })) : [] }),
    set_show_input: value => {
      value = String(value || "");
      if (value.startsWith("app:")) {
        const exe = value.slice(4).toLowerCase();
        if (!appsOk) return Promise.resolve({ ok: false, error: "This Windows can't listen to one program (it needs Windows 11)" });
        if (!exe) return Promise.resolve({ ok: false, error: "Choose a program from the list" });
        data.settings.show_input = `app:${exe}`;
        data.audio = appAudio(exe);
        data.revision++;
        return ok();
      }
      const mic = value === "default" ? fakeMics.find(m => m.default) : fakeMics.find(m => m.id === value);
      if (value && !mic && value !== "default") return Promise.resolve({ ok: false, error: "That microphone isn't there" });
      data.settings.show_input = value;
      data.audio = value
        ? { device: mic ? mic.name : "", listening: false, kind: "microphone", source: value, missing: false, appsOk, sync: { ms: 0, auto: true } }
        : { device: "Headphones (WH-1000XM4)", listening: false, kind: "bluetooth", source: "", missing: false, appsOk, sync: { ms: 200, auto: true } };
      data.revision++;
      return ok();
    },
    reset_stage: () => ok(), search: () => ok(), open_link: () => ok(), restart_app: () => ok(),
    restart_service: () => { data.service = { ...data.service, running: true, reachable: true }; return ok({ state: "done", text: "Glowstage Service restarted." }); },
    pair: () => Promise.resolve({ ok: false, error: "The bridge's link button wasn't pressed." }),
    set_dmx_fixtures: (id, fixtures) => { data.hubs[1].fixtures = fixtures; return ok(); },
    genre_ai_install: () => {
      const g = data.genreAi;
      Object.assign(g, { state: "downloading", progress: 0, message: "Downloading the enhanced genre AI…" });
      const tick = setInterval(() => {
        g.progress = Math.min(1, g.progress + 0.125);
        g.message = `Downloading the enhanced genre AI… ${Math.round(g.progress * 18)} of 18 MB`;
        if (g.progress >= 1) {
          clearInterval(tick);
          Object.assign(g, { state: "done", installed: true, active: "Discogs-EffNet", message: "The enhanced genre AI is installed" });
          if (data.show) Object.assign(data.show, { style: "House / Disco", genres: ["Deep House", "Tech House"], aiModel: "Discogs-EffNet" });
        }
      }, 350);
      return ok();
    },
    genre_ai_remove: () => {
      Object.assign(data.genreAi, { state: "idle", progress: 0, message: "", installed: false, active: "YAMNet" });
      if (data.show) Object.assign(data.show, { style: "Techno", genres: ["Techno", "Electronic music"], aiModel: "YAMNet" });
      return ok();
    },
    openrgb_install: () => {
      const inst = data.openrgb.install;
      Object.assign(inst, { state: "downloading", progress: 0, message: "Downloading OpenRGB…" });
      const tick = setInterval(() => {
        inst.progress = Math.min(1, inst.progress + 0.1);
        inst.message = `Downloading OpenRGB… ${Math.round(inst.progress * 31)} of 31 MB`;
        if (inst.progress >= 1) { clearInterval(tick); Object.assign(inst, { state: "done", message: "OpenRGB 1.1 is installed" }); }
      }, 400);
      return ok();
    },
  } };
})();

/* A real code for the sample link, so the preview shows what the app draws. */
window.SAMPLE_QR = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 41 41" shape-rendering="crispEdges"><rect width="41" height="41" fill="#fff"/><path d="M4,4h7v1h-7zM13,4h1v1h-1zM15,4h2v1h-2zM20,4h1v1h-1zM23,4h1v1h-1zM26,4h3v1h-3zM30,4h7v1h-7zM4,5h1v1h-1zM10,5h1v1h-1zM13,5h1v1h-1zM15,5h2v1h-2zM19,5h3v1h-3zM24,5h2v1h-2zM28,5h1v1h-1zM30,5h1v1h-1zM36,5h1v1h-1zM4,6h1v1h-1zM6,6h3v1h-3zM10,6h1v1h-1zM12,6h1v1h-1zM14,6h1v1h-1zM16,6h1v1h-1zM18,6h1v1h-1zM20,6h1v1h-1zM23,6h1v1h-1zM25,6h3v1h-3zM30,6h1v1h-1zM32,6h3v1h-3zM36,6h1v1h-1zM4,7h1v1h-1zM6,7h3v1h-3zM10,7h1v1h-1zM12,7h4v1h-4zM22,7h1v1h-1zM26,7h1v1h-1zM30,7h1v1h-1zM32,7h3v1h-3zM36,7h1v1h-1zM4,8h1v1h-1zM6,8h3v1h-3zM10,8h1v1h-1zM12,8h1v1h-1zM17,8h8v1h-8zM27,8h2v1h-2zM30,8h1v1h-1zM32,8h3v1h-3zM36,8h1v1h-1zM4,9h1v1h-1zM10,9h1v1h-1zM12,9h1v1h-1zM14,9h1v1h-1zM17,9h1v1h-1zM21,9h2v1h-2zM25,9h1v1h-1zM30,9h1v1h-1zM36,9h1v1h-1zM4,10h7v1h-7zM12,10h1v1h-1zM14,10h1v1h-1zM16,10h1v1h-1zM18,10h1v1h-1zM20,10h1v1h-1zM22,10h1v1h-1zM24,10h1v1h-1zM26,10h1v1h-1zM28,10h1v1h-1zM30,10h7v1h-7zM12,11h2v1h-2zM18,11h1v1h-1zM20,11h1v1h-1zM22,11h1v1h-1zM24,11h2v1h-2zM27,11h2v1h-2zM4,12h1v1h-1zM6,12h5v1h-5zM14,12h1v1h-1zM16,12h2v1h-2zM20,12h3v1h-3zM24,12h1v1h-1zM30,12h5v1h-5zM5,13h3v1h-3zM9,13h1v1h-1zM11,13h1v1h-1zM14,13h5v1h-5zM21,13h1v1h-1zM23,13h1v1h-1zM27,13h5v1h-5zM33,13h2v1h-2zM4,14h2v1h-2zM7,14h1v1h-1zM9,14h3v1h-3zM15,14h7v1h-7zM25,14h2v1h-2zM29,14h1v1h-1zM32,14h1v1h-1zM34,14h2v1h-2zM4,15h1v1h-1zM7,15h2v1h-2zM13,15h3v1h-3zM17,15h1v1h-1zM20,15h4v1h-4zM25,15h2v1h-2zM28,15h1v1h-1zM30,15h1v1h-1zM32,15h5v1h-5zM8,16h3v1h-3zM13,16h1v1h-1zM15,16h2v1h-2zM18,16h1v1h-1zM20,16h1v1h-1zM24,16h3v1h-3zM32,16h2v1h-2zM35,16h1v1h-1zM4,17h4v1h-4zM12,17h1v1h-1zM19,17h1v1h-1zM22,17h1v1h-1zM24,17h1v1h-1zM26,17h1v1h-1zM29,17h2v1h-2zM35,17h2v1h-2zM5,18h1v1h-1zM8,18h4v1h-4zM13,18h1v1h-1zM19,18h2v1h-2zM24,18h1v1h-1zM26,18h1v1h-1zM28,18h1v1h-1zM31,18h1v1h-1zM35,18h1v1h-1zM4,19h6v1h-6zM11,19h1v1h-1zM13,19h1v1h-1zM15,19h2v1h-2zM19,19h1v1h-1zM25,19h1v1h-1zM27,19h3v1h-3zM31,19h4v1h-4zM4,20h3v1h-3zM10,20h2v1h-2zM13,20h1v1h-1zM16,20h1v1h-1zM18,20h2v1h-2zM21,20h4v1h-4zM31,20h2v1h-2zM36,20h1v1h-1zM5,21h1v1h-1zM12,21h1v1h-1zM14,21h1v1h-1zM16,21h1v1h-1zM23,21h1v1h-1zM25,21h7v1h-7zM33,21h4v1h-4zM6,22h2v1h-2zM10,22h3v1h-3zM14,22h1v1h-1zM17,22h4v1h-4zM22,22h1v1h-1zM25,22h1v1h-1zM28,22h1v1h-1zM32,22h1v1h-1zM34,22h1v1h-1zM9,23h1v1h-1zM12,23h1v1h-1zM16,23h4v1h-4zM23,23h3v1h-3zM27,23h1v1h-1zM29,23h2v1h-2zM32,23h4v1h-4zM4,24h1v1h-1zM7,24h1v1h-1zM10,24h2v1h-2zM14,24h3v1h-3zM18,24h2v1h-2zM22,24h3v1h-3zM26,24h4v1h-4zM33,24h1v1h-1zM4,25h2v1h-2zM7,25h2v1h-2zM12,25h3v1h-3zM17,25h4v1h-4zM23,25h5v1h-5zM33,25h2v1h-2zM36,25h1v1h-1zM4,26h1v1h-1zM9,26h2v1h-2zM12,26h2v1h-2zM17,26h2v1h-2zM21,26h2v1h-2zM25,26h1v1h-1zM30,26h1v1h-1zM34,26h2v1h-2zM4,27h1v1h-1zM9,27h1v1h-1zM12,27h2v1h-2zM15,27h3v1h-3zM20,27h1v1h-1zM22,27h2v1h-2zM25,27h3v1h-3zM29,27h1v1h-1zM31,27h1v1h-1zM34,27h2v1h-2zM4,28h1v1h-1zM7,28h1v1h-1zM9,28h2v1h-2zM12,28h3v1h-3zM16,28h2v1h-2zM20,28h3v1h-3zM27,28h7v1h-7zM35,28h1v1h-1zM12,29h1v1h-1zM14,29h2v1h-2zM17,29h2v1h-2zM21,29h1v1h-1zM23,29h1v1h-1zM25,29h2v1h-2zM28,29h1v1h-1zM32,29h1v1h-1zM34,29h3v1h-3zM4,30h7v1h-7zM13,30h1v1h-1zM17,30h3v1h-3zM21,30h1v1h-1zM26,30h3v1h-3zM30,30h1v1h-1zM32,30h1v1h-1zM34,30h2v1h-2zM4,31h1v1h-1zM10,31h1v1h-1zM12,31h2v1h-2zM15,31h3v1h-3zM19,31h4v1h-4zM25,31h2v1h-2zM28,31h1v1h-1zM32,31h1v1h-1zM34,31h2v1h-2zM4,32h1v1h-1zM6,32h3v1h-3zM10,32h1v1h-1zM12,32h1v1h-1zM14,32h1v1h-1zM17,32h1v1h-1zM19,32h2v1h-2zM23,32h4v1h-4zM28,32h6v1h-6zM35,32h2v1h-2zM4,33h1v1h-1zM6,33h3v1h-3zM10,33h1v1h-1zM12,33h1v1h-1zM16,33h4v1h-4zM22,33h2v1h-2zM25,33h1v1h-1zM31,33h2v1h-2zM34,33h3v1h-3zM4,34h1v1h-1zM6,34h3v1h-3zM10,34h1v1h-1zM12,34h1v1h-1zM14,34h1v1h-1zM16,34h1v1h-1zM19,34h4v1h-4zM24,34h1v1h-1zM26,34h1v1h-1zM28,34h4v1h-4zM34,34h1v1h-1zM4,35h1v1h-1zM10,35h1v1h-1zM14,35h2v1h-2zM19,35h1v1h-1zM24,35h5v1h-5zM30,35h5v1h-5zM4,36h7v1h-7zM12,36h4v1h-4zM17,36h1v1h-1zM19,36h4v1h-4zM24,36h1v1h-1zM27,36h6v1h-6zM35,36h1v1h-1z" fill="#000"/></svg>';
