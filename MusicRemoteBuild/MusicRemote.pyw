"""Music Remote: control YouTube Music in Brave from your phone on the same Wi-Fi."""
import ctypes as C
import colorsys
import hashlib
import io
import hmac
import tempfile
import urllib.request
import json
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlsplit
import os
import re
import secrets
import subprocess
import socket
import threading
import time
import sys
import uuid
import webbrowser
import winreg
from ctypes import wintypes as W
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SELF = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__)]

if "--launch" in sys.argv:
    command_line = SELF + ["--quiet"]
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # the new copy starts fresh
    try:  # detached, and outside the browser's process group
        subprocess.Popen(command_line, creationflags=0x01000208, close_fds=True)
    except OSError:
        subprocess.Popen(command_line, creationflags=0x00000208, close_fds=True)
    sys.exit()

try:
    import pystray
    from pystray import Menu, MenuItem as Item
    from PIL import Image, ImageDraw, ImageFilter
    from pycaw.pycaw import IAudioMeterInformation
    import asyncio
    import datetime
    import comtypes
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
    from winrt.windows.storage.streams import Buffer, InputStreamOptions
    import winrt.windows.foundation.collections
except ImportError:
    C.windll.user32.MessageBoxW(0, "Run this once in Command Prompt:\n\npip install pystray pillow pycaw winrt-Windows.Media.Control winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Storage.Streams",
                                "Music Remote", 0x40030)
    sys.exit()

kernel32 = C.WinDLL("kernel32", use_last_error=True)
only_one = kernel32.CreateMutexW(None, False, "MusicRemoteTray")
if C.get_last_error() == 183:  # already running
    if "--quiet" not in sys.argv:
        C.windll.user32.MessageBoxW(0, "Music Remote is already in the tray (near the clock).",
                                    "Music Remote", 0x40040)
    sys.exit()

if getattr(sys, "frozen", False):  # installed app: keep keys and settings apart from the program
    HERE = Path(os.environ["LOCALAPPDATA"]) / "MusicRemote"
    HERE.mkdir(exist_ok=True)
else:
    HERE = Path(__file__).resolve().parent
RESERVED = {8765, 8766}  # used by another project


def free_port():
    """Keep the same port between runs; otherwise take the next free one."""
    memory = HERE / "port.txt"
    saved = [int(memory.read_text())] if memory.exists() else []
    for port in saved + list(range(8767, 8900)):
        if port in RESERVED:
            continue
        with socket.socket() as probe:
            probe.settimeout(0.3)
            if probe.connect_ex(("127.0.0.1", port)) == 0:  # something is already answering
                continue
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
        memory.write_text(str(port))
        return port
    raise OSError("No free port between 8767 and 8899")


PORT = free_port()
VERSION = "1.8.1"
def secret(name):
    f = HERE / name
    if not f.exists() or len(f.read_text().strip()) < 30:
        f.write_text(secrets.token_urlsafe(32))
    return f.read_text().strip()


KEY, SYNC = secret("remote_key.txt"), secret("sync_key.txt")
ALLOW_WIFI = HERE / "allow_wifi.txt"


def same(a, b):
    return hmac.compare_digest(a.encode(), b.encode())


# ---------- Brave extension (written to disk on start) ----------
MANIFEST = {
    "manifest_version": 3, "name": "Music Remote", "version": "10.0",
    "key": "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAz9hPe55jNRgP2xBUtmj6rZ9NJrgQhA8BAJi3qybFSNwyD2uJgU6Qerzh7jWI5t1II0XonfayCuZHFP0LsRgLTQXlDeftdE/YomlBycabI8KAnfMS2N5zX+KMPLm+1uV6MoVWgBAjFNEqqGFnBZwKWGUvJABeFwXqQXBKYciYLCPac/bdjjAUyotxJ+XzOgTvbjSdoOGYtI+YfAQ+v2+2q7jsLbwusJRWWhYbhlctEezWkq8QrsidCsLc5ZU1QwnSNVp2zrDVwp8kZgTC5JHRnhp1NgyStv/SzUtanbeSrBlEXBnLqRbnUuEQLWDw7/RuGgFkyRZUvTTeONx2ZAgI9wIDAQAB",
    "action": {"default_title": "Music Remote"},
    "permissions": ["scripting", "alarms", "nativeMessaging"],
    "host_permissions": ["http://127.0.0.1/*", "https://music.youtube.com/*", "https://www.youtube.com/*",
                         "https://open.spotify.com/*", "https://music.apple.com/*"],
    "background": {"service_worker": "background.js"},
    "content_scripts": [{"matches": ["https://music.youtube.com/*"], "js": ["content.js"]}],
}
BACKGROUND = r"""
// start the tray app when the browser opens, and from the toolbar button
function launch() {
  const port = chrome.runtime.connectNative("com.musicremote.launcher");
  port.onDisconnect.addListener(() => void chrome.runtime.lastError);
}
chrome.runtime.onStartup.addListener(launch);
chrome.runtime.onInstalled.addListener(launch);
chrome.action.onClicked.addListener(() => {
  launch();
  setTimeout(() => chrome.tabs.create({url: "PLAYER_URL"}), 1500);
});
const SITES = {"music.youtube.com": "YouTube Music", "www.youtube.com": "YouTube",
               "open.spotify.com": "Spotify", "music.apple.com": "Apple Music"};
const URLS = Object.keys(SITES).map(h => "https://" + h + "/*");
const WHO = Math.random().toString(36).slice(2);
const post = body => fetch("http://127.0.0.1:SYNC_PORT/sync", {method: "POST", headers: {"X-Sync": "SYNC_TOKEN"},
                                         body: JSON.stringify(body)})
  .then(r => r.json());

// unmute every tab this extension muted, except the ones listed.
// Asks the browser each time, so nothing is forgotten if the extension restarts.
async function release(keep) {
  for (const t of await chrome.tabs.query({muted: true}))
    if (t.mutedInfo?.extensionId === chrome.runtime.id && !keep.includes(t.id))
      chrome.tabs.update(t.id, {muted: false}).catch(() => {});
}
function focus(cmds) {
  for (const c of cmds.filter(c => c.do === "mute")) {
    for (const id of c.value) chrome.tabs.update(id, {muted: true}).catch(() => {});
    release(c.value);
  }
  for (const c of cmds.filter(c => c.do === "vtoggle"))
    chrome.scripting.executeScript({target: {tabId: c.value}, func: () => {
      const v = document.querySelector("video");
      if (v) v.paused ? v.play() : v.pause();
    }}).catch(() => {});
  for (const c of cmds.filter(c => ["vseek", "vnext", "vprev", "vplay", "vpause"].includes(c.do)))
    chrome.scripting.executeScript({target: {tabId: c.value}, args: [c.do, c.at || 0], func: (what, at) => {
      const v = document.querySelector("video");
      if (what === "vpause" && v) v.pause();
      if (what === "vplay" && v) v.play();
      if (what === "vseek" && v) v.currentTime = at;
      if (what === "vnext") document.querySelector(".ytp-next-button")?.click();
      if (what === "vprev") history.back();
    }}).catch(() => {});
  for (const c of cmds.filter(c => c.do === "focus"))
    chrome.tabs.update(c.value, {active: true})
      .then(t => chrome.windows.update(t.windowId, {focused: true})).catch(() => {});
}

// list every open player tab, playing or not
async function scan() {
  const tabs = await chrome.tabs.query({url: URLS});
  const peek = () => {
    const v = document.querySelector("video");
    const link = document.querySelector("a.ytp-title-link");
    const id = link && link.href && new URL(link.href).searchParams.get("v");
    return v && {time: v.currentTime, paused: v.paused, length: v.duration || 0,
      ad: !!document.querySelector(".ad-showing"), ...(id ? {video: id} : {})};
  };
  const open = await Promise.all(tabs.map(async t => {
    const url = new URL(t.url);
    const item = {id: t.id, site: SITES[url.hostname], title: t.title, audible: t.audible};
    if (url.hostname.endsWith("youtube.com")) {
      const [r] = await chrome.scripting.executeScript({target: {tabId: t.id}, func: peek}).catch(() => []);
      Object.assign(item, {video: url.searchParams.get("v")}, r?.result || {});
    }
    return item;
  }));
  const cmds = await post({open, who: WHO, ext: chrome.runtime.getManifest().version});
  if (cmds.some(c => c.do === "reload")) return chrome.runtime.reload();
  focus(cmds);
  for (const t of tabs)  // wake quiet YouTube Music tabs
    if (t.url.startsWith("https://music.")) chrome.tabs.sendMessage(t.id, {do: "report"}).catch(() => {});
}
const tick = () => scan().catch(() => release([]));
setInterval(tick, 2000);
chrome.alarms.create("wake", {periodInMinutes: 0.5});
chrome.alarms.onAlarm.addListener(tick);
chrome.tabs.onUpdated.addListener(tick);
chrome.tabs.onRemoved.addListener(tick);

// after install or reload, start reporting without pressing F5
chrome.runtime.onInstalled.addListener(async () => {
  for (const t of await chrome.tabs.query({url: "https://music.youtube.com/*"}))
    chrome.scripting.executeScript({target: {tabId: t.id}, files: ["content.js"]}).catch(() => {});
});

chrome.runtime.onMessage.addListener((state, sender, reply) => {
  state.tab = sender.tab.id;
  state.v = 8;
  state.who = WHO;
  post(state).then(cmds => {
    focus(cmds);
    const mine = [];
    for (const c of cmds.filter(c => c.do !== "focus"))
      c.tab === sender.tab.id ? mine.push(c) : chrome.tabs.sendMessage(c.tab, c).catch(() => {});
    reply(mine);
  }).catch(() => reply([]));
  return true;
});
"""
CONTENT = r"""
(() => {
const $ = s => document.querySelector(s);
const queue = () => [...document.querySelectorAll("ytmusic-player-queue-item")]
  .filter(i => !i.closest("#counterpart-renderer"));
const text = (el, s) => el?.querySelector(s)?.textContent.trim() || "";

function run(c) {
  const v = $("video");
  if (!v) return;
  if (c.do === "pause") v.pause();
  if (c.do === "toggle") v.paused ? v.play() : v.pause();
  if (c.do === "next") $("ytmusic-player-bar .next-button")?.click();
  if (c.do === "prev") $("ytmusic-player-bar .previous-button")?.click();
  if (c.do === "seek") v.currentTime = c.value;
  if (c.do === "volume") { v.muted = false; v.volume = c.value / 100; }
  if (c.do === "pick") queue()[c.value]?.querySelector("ytmusic-play-button-renderer")?.click();
}

function report() {
  if (!chrome.runtime?.id) return clearInterval(timer);  // extension was reloaded
  const v = $("video"), bar = $("ytmusic-player-bar");
  if (!v || !bar) return;
  chrome.runtime.sendMessage({
    title: text(bar, ".title"), artist: text(bar, ".byline"),
    art: bar.querySelector("img.image")?.src || "",
    time: v.currentTime, length: v.duration || 0,
    volume: Math.round(v.volume * 100), paused: v.paused,
    queue: queue().map(i => ({t: text(i, ".song-title"), a: text(i, ".byline"),
                              on: i.hasAttribute("selected")}))
  }, cmds => { void chrome.runtime.lastError; (cmds || []).forEach(run); });
}
const timer = setInterval(report, 1000);
chrome.runtime.onMessage.addListener(c => { run(c); report(); });
})();
"""

# ---------- Phone page ----------
PAGE = r"""<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Music Remote</title>
<style>
:root{--tint:#7c5cff;--blur:24px;--glass:.14}
body{margin:0;min-height:100vh;font-family:system-ui,sans-serif;color:#fff;background:#0d0b16}
#bg{position:fixed;inset:-40px;background:center/cover;filter:blur(40px) brightness(.55);z-index:-1}
.card{margin:14px;padding:18px;border-radius:26px;text-align:center;
 background:rgba(255,255,255,var(--glass));border:1px solid #fff3;
 backdrop-filter:blur(var(--blur));-webkit-backdrop-filter:blur(var(--blur))}
img{width:70%;aspect-ratio:1;object-fit:cover;border-radius:20px;box-shadow:0 12px 40px #0008}
button{border:0;border-radius:50px;padding:14px 22px;margin:6px;font-size:22px;color:#fff;background:#fff2}
#play{background:var(--tint)}
input[type=range]{width:100%;accent-color:var(--tint)}
li{list-style:none;padding:10px;border-radius:12px;text-align:left}
button.sel{background:var(--tint)} #chips button{font-size:16px;padding:8px 14px}
input[type=number]{width:5em;padding:8px;border:0;border-radius:10px;background:#fff2;color:#fff}
li.on{background:var(--tint)} ul{padding:0;max-height:45vh;overflow:auto}
small{opacity:.7}
@media (min-width:800px){
 body{display:grid;grid-template-columns:400px minmax(0,560px);justify-content:center;align-content:start}
 #bg + .card{grid-row:span 3;position:sticky;top:0;align-self:start}
 .card{margin:8px;padding:14px}
 img{width:min(70%,38vh)}
 ul{max-height:32vh}
}
/* frosted glass theme */
body{font-family:-apple-system,"SF Pro Display","Segoe UI Variable",system-ui,sans-serif}
#bg{inset:-120px;filter:blur(70px) saturate(2) brightness(.6);transition:background-image 1s}
.card{border-radius:30px;border:1px solid #ffffff24;box-shadow:inset 0 1px 0 #fff3,0 20px 60px #0006;
 backdrop-filter:blur(var(--blur)) saturate(180%);-webkit-backdrop-filter:blur(var(--blur)) saturate(180%)}
#art{width:min(100%,46vh);border-radius:14px;box-shadow:0 24px 60px #000a}
h3{margin:18px 0 2px;font-size:20px} small{font-size:13px}
#seek,#volume{-webkit-appearance:none;appearance:none;height:6px;border-radius:9px;margin:16px 0 6px;
 background:linear-gradient(90deg,#fffd var(--p,0%),#fff3 var(--p,0%))}
#seek::-webkit-slider-thumb,#volume::-webkit-slider-thumb{-webkit-appearance:none;width:12px;height:12px;border-radius:50%;background:#fff}
button{font-size:15px;padding:10px 18px;background:#ffffff1f;transition:transform .12s,background .2s}
button:active{transform:scale(.9)}
.transport{display:flex;justify-content:center;gap:28px;margin:8px 0}
.transport button,#play{background:none;padding:8px}
.i{width:34px;height:34px;fill:#fff;display:block} #play .i{width:46px;height:46px}
#play .stop,#play.paused .go{display:block} #play .go,#play.paused .stop{display:none}
select{background:#0006;color:#fff;border:0;border-radius:10px;padding:8px 12px}
ul{scrollbar-width:thin;scrollbar-color:#fff4 transparent}
#tabs button{touch-action:manipulation;user-select:none;display:block;width:100%;margin:4px 0;font-size:13px;text-align:left;border-radius:12px;
 white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
li{cursor:pointer;border-bottom:1px solid #ffffff14} li:hover{background:#ffffff14}
#side{order:-1}
@media (max-width:799px){body{display:flex;flex-direction:column}}
@media (min-width:800px){#side{grid-column:1/-1}}
@media (min-width:1150px){
 body{padding-left:250px}
 #side{position:fixed;left:8px;top:8px;margin:0;width:200px;max-height:calc(100vh - 46px);overflow:auto}
}
html{overflow-y:scroll}
.card[hidden]{display:none}
#frame{aspect-ratio:16/9;border-radius:16px;overflow:hidden;background:#000} #frame iframe{width:100%;height:100%;border:0}
@media (min-width:800px){#bg + .card{grid-row:span 4}}
/* 1.5 player layout */
#top{display:flex;align-items:center;gap:10px;margin-bottom:10px;text-align:left}
#top small:first-child{font-weight:600} #badge{margin-left:auto}
#gear{margin:0;padding:6px;background:none;margin-left:auto} #badge+#gear{margin-left:0} #gear .i{width:22px;height:22px}
#screen[hidden],#settings[hidden]{display:none}
#screen button{font-size:13px;padding:7px 12px} #screen:not([hidden]) ~ #art{display:none}
#art{width:min(100%,40vh)}
#settings{position:fixed;inset:0;z-index:20;background:#0009;display:flex;align-items:center;justify-content:center}
#sheet{width:min(92vw,420px);max-height:88vh;overflow:auto;background:#1c1c24ee;margin:0}
#shut{float:right;margin:0;background:var(--tint)} #sheet>div{clear:both} hr{border:0;border-top:1px solid #fff2;margin:16px 0}
@media (min-width:800px){
 body{grid-template-columns:440px minmax(0,520px)}
 #bg + .card{grid-row:auto;max-height:calc(100vh - 44px);overflow:auto;scrollbar-width:thin}
 #queue{height:calc(100vh - 62px);display:flex;flex-direction:column;align-self:start}
 #queue ul{max-height:none;flex:1;min-height:0}
}
@media (min-width:1150px){ body{grid-template-columns:440px minmax(0,460px)} }
@media (min-width:800px){
 body.theater{grid-template-columns:minmax(0,1fr) 320px}
 .theater #frame{width:min(100%,100vh);margin:auto}
 .theater #seek{margin-top:6px} .theater h3{margin-top:8px}
}
</style>
<div id="bg"></div>
<div class="card"><div id="top"><small>Music Remote VERSION_HERE</small><small id="badge"></small><button id="gear" aria-label="Settings"><svg class="i" viewBox="0 0 24 24"><path fill-rule="evenodd" d="M10 2h4l.5 3 1.7.7 2.5-1.8 2.8 2.8-1.8 2.5.7 1.7 3 .5v4l-3 .5-.7 1.7 1.8 2.5-2.8 2.8-2.5-1.8-1.7.7-.5 3h-4l-.5-3-1.7-.7-2.5 1.8-2.8-2.8 1.8-2.5-.7-1.7-3-.5v-4l3-.5.7-1.7-1.8-2.5 2.8-2.8 2.5 1.8 1.7-.7zM12 8.5a3.5 3.5 0 100 7 3.5 3.5 0 000-7z"/></svg></button></div>
<div id="screen" hidden><div id="frame"></div>
 <button id="vsound">🔇 Sound here</button><button id="vplay">Play / pause</button><button id="vsync">Sync</button><button id="vopen">Open tab</button><button id="vclose">Close video</button>
 <p><small id="vnote">Sound comes from the laptop.</small></p></div><img id="art" alt=""><h3 id="title">Connecting…</h3><small id="artist"></small>
 <p><select id="source"></select></p>
 
 <input type="range" id="seek"><small id="clock"></small><br>
 <div class="transport"><button data-do="prev" aria-label="Previous"><svg class="i" viewBox="0 0 24 24"><path d="M11 6v12L3 12zM20 6v12l-8-6z"/></svg></button><button data-do="toggle" id="play" aria-label="Play or pause"><svg class="i go" viewBox="0 0 24 24"><path d="M7 4v16l13-8z"/></svg><svg class="i stop" viewBox="0 0 24 24"><path d="M6 4h4v16H6zM14 4h4v16h-4z"/></svg></button><button data-do="next" aria-label="Next"><svg class="i" viewBox="0 0 24 24"><path d="M4 6l8 6-8 6zM13 6l8 6-8 6z"/></svg></button></div>
 <div>🔊 <input type="range" id="volume" max="100"></div></div>


<div class="card" id="queue"><b>Up next</b><ul id="list"></ul></div>

<div class="card" id="side"><div id="tabs"></div><p id="warn"></p></div>
<div id="settings" hidden><div class="card" id="sheet">
<button id="shut">Done</button>
<div><b>Lid and sleep timer</b><br>
 <button data-mode="keep">Keep playing</button><button data-mode="timer">Sleep timer</button><button data-mode="off">Off</button>
 <p id="chips"><button data-min="15">15</button><button data-min="30">30</button><button data-min="45">45</button><button data-min="60">60</button></p>
 <p>Minutes <input type="number" id="minutes" min="1" max="600" value="30"></p>
 <label><input type="checkbox" id="sleep" checked> Sleep the laptop when time is up</label>
 <p id="status"></p></div>
<hr>
<details open><summary>Customise the glass</summary>
 <p>Colour <input type="color" id="tint" value="#7c5cff"></p>
 Blur <input type="range" id="blur" max="80" value="40">
 Frost <input type="range" id="glass" max="50" value="14"></details>
</div></div>
<script>
const key = new URLSearchParams(location.search).get("k");
const el = id => document.getElementById(id);
history.replaceState(null, "", location.pathname);
const send = (what, value) => fetch("/cmd?k=" + key,
  {method: "POST", body: JSON.stringify({do: what, value})});
document.querySelectorAll("[data-do]").forEach(b => b.onclick = () => send(b.dataset.do));
let held = null;
const fill = r => r.style.setProperty("--p", (100 * r.value / (r.max || 100) || 0) + "%");
for (const id of ["seek", "volume"]) {
  el(id).oninput = () => { held = id; fill(el(id)); };
  el(id).onchange = () => { send(id, +el(id).value); setTimeout(() => held = null, 1500); };
}
const units = {tint: v => v, blur: v => v + "px", glass: v => v / 100};
for (const id in units) {
  try { el(id).value = localStorage[id] || el(id).value; } catch {}
  const apply = () => {
    document.documentElement.style.setProperty("--" + id, units[id](el(id).value));
    try { localStorage[id] = el(id).value; } catch {}
  };
  el(id).oninput = apply; apply();
}
const mmss = s => Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");
let mode = "off", editing = 0;
const save = () => {
  editing = Date.now();
  send("settings", {mode, minutes: +el("minutes").value, sleep: el("sleep").checked});
};
const mark = () => document.querySelectorAll("[data-mode]")
  .forEach(b => b.classList.toggle("sel", b.dataset.mode === mode));
document.querySelectorAll("[data-mode]").forEach(b =>
  b.onclick = () => { mode = b.dataset.mode; mark(); save(); });
document.querySelectorAll("[data-min]").forEach(b =>
  b.onclick = () => { el("minutes").value = b.dataset.min; save(); });
el("minutes").onchange = el("sleep").onchange = save;
function showLid(l) {
  el("badge").textContent = l.mode === "off" ? "" : l.mode === "keep" ? "Keep playing on"
    : l.left != null ? "Sleep in " + mmss(l.left) : "Sleep timer on";
  const busy = Date.now() - editing < 3000 || document.activeElement === el("minutes");
  if (!busy) { mode = l.mode; el("minutes").value = l.minutes; el("sleep").checked = l.sleep; mark(); }
  el("status").textContent = l.error ||
    (l.mode === "off" ? "Closing the lid works as normal." :
     l.mode === "keep" ? "Close the lid and the music continues." :
     l.done ? "Time is up. Music stopped." :
     l.left != null ? "Stopping in " + mmss(l.left) : "Countdown starts when you close the lid.");
}
el("source").onchange = () => send("source", el("source").value);
let listed = "";
function showSources(s) {
  const key = JSON.stringify(s.sources || []);
  if (key !== listed) {
    listed = key;
    el("source").replaceChildren(new Option("Auto (whatever is playing)", "auto"),
      ...(s.sources || []).map(x => new Option(x.name, x.id)));
  }
  if (document.activeElement !== el("source")) el("source").value = s.source;
}
let tabsKey = "";
function showTabs(s) {
  const players = s.players || [];
  const key = JSON.stringify([players.map(p => [p.id, p.site, p.title, p.playing, p.selected, p.control, !!p.video]), s.manual, s.scanning]);
  if (key === tabsKey) return;
  tabsKey = key;
  const make = (label, on) => {
    const b = document.createElement("button");
    b.textContent = label;
    b.className = on ? "sel" : "";
    return b;
  };
  const rows = players.map(p => {
    const b = make((p.playing ? "▶ " : "♪ ") + p.site + (p.title ? " · " + p.title : ""), p.selected);
    const own = p.kind === "tab" && p.site === "YouTube Music" && p.control;
    b.onclick = () => {
      tabsKey = "";
      if (p.video) watch(p.id);
      if (own) send("select", p.id);
      else if (p.video) return;
      else if (p.kind === "tab") send("focus", p.id);
      else if (p.id) send("source", p.id);
    };
    if (p.kind === "tab") b.ondblclick = () => send("focus", p.id);
    return b;
  });
  if (s.manual) {
    const auto = make("Auto (follow what is playing)");
    auto.onclick = () => { tabsKey = ""; send("select", null); };
    rows.unshift(auto);
  }
  const head = document.createElement("small");
  head.textContent = !s.scanning ? "Reload the extension in brave://extensions to list tabs"
    : players.length ? "Open players" : "No music player open";
  el("tabs").replaceChildren(head, ...rows);
}
let last = "", current = "", wanted = "";
el("gear").onclick = () => el("settings").hidden = false;
el("shut").onclick = () => el("settings").hidden = true;
el("settings").onclick = e => { if (e.target === el("settings")) el("settings").hidden = true; };
let watching = null, shown = null, state = {}, dismissed = "", soundHere = false, lastSeen = 0, seenState = 0, want = null, quietUntil = 0;
const blocked = new Set();  // videos whose owner does not allow playing them here
const tell = (func, ...args) => el("yt")?.contentWindow?.postMessage(
  JSON.stringify({event: "command", func, args}), "*");
function load(p) {
  const f = document.createElement("iframe");
  f.id = "yt";
  f.allow = "autoplay; encrypted-media; fullscreen";
  f.referrerPolicy = "strict-origin-when-cross-origin";
  f.src = `https://www.youtube.com/embed/${encodeURIComponent(p.video)}?autoplay=1&mute=1&playsinline=1` +
    `&enablejsapi=1&start=${Math.floor(p.time)}`;
  f.onload = () => {
    f.contentWindow.postMessage(JSON.stringify({event: "listening", id: "yt"}), "*");
    tell("addEventListener", "onError");
    tell("addEventListener", "onStateChange");
    if (soundHere) tell("unMute");
  };
  el("frame").replaceChildren(f);
  seenState = 0; want = null; quietUntil = Date.now() + 3000;  // ignore start-up events
  shown = {video: p.video, paused: p.paused, time: p.time, at: Date.now()};
}
addEventListener("message", e => {
  if (!/youtube\.com$/.test(e.origin) || !shown) return;
  try {
    const data = JSON.parse(e.data);
    if (data.event === "onError") { blocked.add(shown.video); screenSync(state); }
    if (data.event === "onStateChange" && (data.info === 1 || data.info === 2)) userChanged(data.info);
  } catch {}
});
function userChanged(now) {  // 1 = playing, 2 = paused
  const before = seenState;
  seenState = now;
  const paused = now === 2;
  if (!before || Date.now() < quietUntil || paused === shown.paused) return;
  const p = choose(state);
  if (!p || p.ad) return;
  want = {paused, until: Date.now() + 6000};  // hold until the tab reports the change
  shown.paused = paused;
  send(paused ? "vpause" : "vplay", p.id);
}
// which video to show: one you clicked, or whatever video is playing
function choose(s) {
  const players = s.players || [];
  const clicked = players.find(x => x.id === watching && x.video);
  if (clicked) return clicked;
  const title = (s.title || "").toLowerCase();
  const p = players.find(x => x.selected && x.video) ||
    players.find(x => x.playing && x.video && title && x.title.toLowerCase().includes(title));
  // YouTube Music uses video thumbnails for music videos and album covers for plain songs
  return p && (p.site === "YouTube" || (s.art || "").includes("ytimg.com")) ? p : null;
}
function watch(id) {
  const p = (state.players || []).find(x => x.id === id);
  watching = p && p.site === "YouTube" ? id : null;
  dismissed = "";
  if (p) blocked.delete(p.video);
  if (watching) send("select", watching);
  screenSync(state);
}
function screenSync(s) {
  state = s;
  let p = choose(s);
  const refused = p && blocked.has(p.video);
  if (p && (refused || dismissed === p.video)) p = null;
  if (p) lastSeen = Date.now();
  else if (shown && !refused && !dismissed && watching && Date.now() - lastSeen < 8000) return;
  if (soundHere && p) {
    send("quiet", p.id);  // repeated, so the tab unmutes itself if this page closes
    if (s.lid?.done) tell("pauseVideo");  // sleep timer applies here too
  }
  el("screen").hidden = !p;
  document.body.classList.toggle("theater", !!p);
  el("warn").textContent = refused ? "This video only plays on YouTube. Double-click its tab to watch." : s.warn || "";
  if (!p) { if (soundHere) {
      send("unquiet");
      soundHere = false;
      el("vsound").textContent = "🔇 Sound here";
      el("vsound").classList.remove("sel");
      el("vnote").textContent = "Sound comes from the laptop.";
    }
    if (shown) { el("frame").replaceChildren(); shown = null; } return; }
  if (!shown || shown.video !== p.video) return load(p);
  if (want) {
    if (p.paused === want.paused || Date.now() > want.until) want = null;
    else p = {...p, paused: want.paused};
  }
  if (p.ad) return;  // the tab's clock is the advert's, so don't follow it
  const expected = shown.time + (shown.paused ? 0 : (Date.now() - shown.at) / 1000);
  if (Math.abs(p.time - expected) > 6) tell("seekTo", p.time, true);
  if (p.paused !== shown.paused) tell(p.paused ? "pauseVideo" : "playVideo");
  shown = {video: p.video, paused: p.paused, time: p.time, at: Date.now()};
}
el("vplay").onclick = () => shown && send("vtoggle", choose(state)?.id);
el("vopen").onclick = () => send("focus", choose(state)?.id);
el("vclose").onclick = () => { dismissed = shown?.video || ""; watching = null; screenSync(state); };
el("vsound").onclick = () => {
  soundHere = !soundHere;
  tell(soundHere ? "unMute" : "mute");
  send(soundHere ? "quiet" : "unquiet", choose(state)?.id);
  el("vsound").textContent = soundHere ? "🔊 Sound here" : "🔇 Sound here";
  el("vsound").classList.toggle("sel", soundHere);
  el("vnote").textContent = soundHere ? "Sound plays from this player. The tab is muted." : "Sound comes from the laptop.";
};
el("vsync").onclick = () => { shown = null; screenSync(state); };
// bring the playing song to the top, only when the song changes, so browsing is not interrupted
function follow(queue) {
  const i = queue.findIndex(q => q.on);
  const song = i < 0 ? "" : queue[i].t + "|" + queue[i].a;
  if (song === current) return;
  current = song;
  const list = el("list"), li = list.children[i];
  if (li) list.scrollTo({behavior: "smooth",
    top: list.scrollTop + li.getBoundingClientRect().top - list.getBoundingClientRect().top});
}
async function refresh() {
  try {
    const s = await (await fetch("/state?k=" + key)).json();
    showLid(s.lid);
    showSources(s);
    showTabs(s);
    screenSync(s);
    el("title").textContent = s.title || "Play something in any app";
    el("artist").textContent = s.artist || "";
    const tube = (s.players || []).find(x => x.playing && x.site === "YouTube" && x.video);
    const art = (tube && !(s.queue || []).length ? `https://i.ytimg.com/vi/${tube.video}/hqdefault.jpg` : s.art || "").replace(/=w\d+-h\d+/, "=w1200-h1200");
    if (art && wanted !== art) {
      const img = new Image();
      wanted = art;
      img.onload = () => { if (wanted !== art) return; el("art").src = art; el("bg").style.backgroundImage = `url("${art}")`; };
      img.src = art;
    }
    if (held !== "seek") { el("seek").max = s.length || 0; el("seek").value = s.time || 0; }
    if (held !== "volume") el("volume").value = s.volume ?? 50;
    el("clock").textContent = mmss(s.time || 0) + " / " + mmss(s.length || 0);
    el("play").classList.toggle("paused", !!s.paused);
    for (const id of ["seek", "volume"]) fill(el(id));
    const now = JSON.stringify([s.queue || [], s.note]);
    if (now !== last) {
      last = now;
      const at = el("list").scrollTop;
      el("list").replaceChildren(...(s.queue || []).map((q, i) => {
        const li = document.createElement("li"), small = document.createElement("small");
        small.textContent = q.a; li.append(q.t, document.createElement("br"), small);
        li.className = q.on ? "on" : ""; li.onclick = () => send("pick", i);
        return li;
      }));
      el("list").scrollTop = at;
      follow(s.queue || []);
      if (!(s.queue || []).length) el("list").textContent = s.note || "";
    }
  } catch { el("title").textContent = "Laptop not reachable"; }
  setTimeout(refresh, 1000);
}
refresh();
</script>
"""

browsers = {}  # browser id -> (its player tabs, time)
last_match = [None, 0.0]  # tab that last matched, to ride over song changes
apps = []  # desktop players that are running
reloads = {}  # old extension version -> times asked to reload
quiet = {}  # tab id -> last time the player asked for it to be muted
tabs, commands = {}, []  # tab id -> (state, time); (tab id, command)
lock = threading.Lock()


# ---------- Lid settings and sleep timer ----------
SAVE = os.path.join(os.environ["LOCALAPPDATA"], "MusicLid.txt")
LID = ["SCHEME_CURRENT", "SUB_BUTTONS", "LIDACTION"]
powrprof = C.WinDLL("powrprof")
cfg = {"mode": "off", "minutes": 30, "sleep": True, "error": ""}
timer = {"deadline": None, "done": False}
lid_closed = False
lid_lock = threading.Lock()


def powercfg(*args):
    return subprocess.run(["powercfg", *args], capture_output=True, text=True,
                          errors="ignore", check=True,
                          creationflags=subprocess.CREATE_NO_WINDOW).stdout


def set_lid(ac, dc):
    powercfg("/setacvalueindex", *LID, str(ac))
    powercfg("/setdcvalueindex", *LID, str(dc))
    powercfg("/setactive", "SCHEME_CURRENT")


def keep_lid_awake():
    if not os.path.exists(SAVE):  # remember the original setting only once
        ac, dc = re.findall(r"0x[0-9a-fA-F]+", powercfg("/qh", *LID))[-2:]
        with open(SAVE, "w") as f:
            f.write(f"{int(ac, 16)} {int(dc, 16)}")
    set_lid(0, 0)


def restore_lid():
    if os.path.exists(SAVE):
        with open(SAVE) as f:
            ac, dc = f.read().split()
        set_lid(int(ac, 0), int(dc, 0))
        os.remove(SAVE)


def apply_settings(value):
    with lid_lock:
        try:
            restore_lid() if value["mode"] == "off" else keep_lid_awake()
        except Exception:
            cfg["error"] = "Could not change the lid setting. Run as administrator."
            return
        cfg.update(mode=value["mode"], sleep=bool(value["sleep"]), error="",
                   minutes=max(1, min(600, int(value["minutes"] or 30))))
        timer.update(deadline=None, done=False)


def lid_info():
    left = timer["deadline"] and max(0, int(timer["deadline"] - time.monotonic()))
    return {**cfg, "left": left, "done": timer["done"]}


CALLBACK = C.WINFUNCTYPE(W.ULONG, C.c_void_p, W.ULONG, C.c_void_p)


def on_lid(_context, _kind, setting):
    global lid_closed
    if setting:
        lid_closed = C.c_ubyte.from_address(setting + 20).value == 0
    return 0


class Subscribe(C.Structure):
    _fields_ = [("Callback", CALLBACK), ("Context", C.c_void_p)]


def watch():
    while True:
        sleep_now = False
        with lid_lock:
            if cfg["mode"] != "timer" or not lid_closed:
                timer.update(deadline=None, done=False)
                if not lid_closed:
                    media(unmute())
            elif not timer["done"]:
                timer["deadline"] = timer["deadline"] or time.monotonic() + cfg["minutes"] * 60
                if time.monotonic() >= timer["deadline"]:
                    timer.update(deadline=None, done=True)
                    C.windll.user32.keybd_event(0xB2, 0, 0, 0)  # media Stop
                    C.windll.user32.keybd_event(0xB2, 0, 2, 0)
                    sleep_now = cfg["sleep"]
                    media(time_up(not sleep_now))
            awake = cfg["mode"] != "off" and not timer["done"]
        # must be set from this same long-running thread
        C.windll.kernel32.SetThreadExecutionState(0x80000001 if awake else 0x80000000)
        if sleep_now:
            time.sleep(3)
            powrprof.SetSuspendState(0, 0, 0)
        time.sleep(0.5)


subscription = Subscribe(CALLBACK(on_lid), None)
handle = C.c_void_p()
guid = (C.c_ubyte * 16).from_buffer_copy(
    uuid.UUID("ba3e0f4d-b817-4094-a2d1-d56379e6a0f3").bytes_le)
powrprof.PowerSettingRegisterNotification(
    C.byref(guid), 2, C.byref(subscription), C.byref(handle))
restore_lid()  # undo anything left over from a crash


# ---------- Any player: Windows media sessions ----------
loop = asyncio.new_event_loop()
now, sources = {}, []
picked = "auto"
chosen_tab = None  # player picked in the list; None = follow what is playing
art = {"id": 0, "data": b"", "song": None}
speaker = None
muted_by_us = False


def media(coro):
    asyncio.run_coroutine_threadsafe(coro, loop)


def app_name(app_id):
    name = app_id.split("!")[-1].replace(".exe", "")
    if name == "App":
        name = app_id.split("_")[0].split(".")[-1].replace("AppleMusicWin", "Apple Music")
    return "Firefox" if name.startswith("308046B0") else name


def playing(session):
    return int(session.get_playback_info().playback_status) == 4


async def choose_session():
    manager = await Manager.request_async()
    found = list(manager.get_sessions())
    sources[:] = [{"id": x.source_app_user_model_id, "name": app_name(x.source_app_user_model_id)}
                  for x in found]
    if picked != "auto":
        return next((x for x in found if x.source_app_user_model_id == picked), None), found
    current = manager.get_current_session()
    if current and playing(current):
        return current, found
    return next((x for x in found if playing(x)), current), found


async def read_art(ref, song):
    if art["song"] == song and art["data"]:
        return
    art.update(song=song, data=b"", id=art["id"] + 1)
    if ref:
        stream = await ref.open_read_async()
        result = await stream.read_async(Buffer(stream.size), stream.size, InputStreamOptions.READ_AHEAD)
        art["data"] = bytes(memoryview(result))


async def refresh():
    global now
    session, _ = await choose_session()
    info = {"volume": round(speaker.GetMasterVolumeLevelScalar() * 100), "title": "", "queue": []}
    if session:
        props = await session.try_get_media_properties_async()
        line = session.get_timeline_properties()
        position = line.position.total_seconds()
        if playing(session):
            age = datetime.datetime.now(datetime.timezone.utc) - line.last_updated_time
            position += max(0, min(age.total_seconds(), 36000))
        length = line.end_time.total_seconds()
        try:
            await read_art(props.thumbnail, (props.title, props.artist))
        except OSError:
            pass
        info.update(title=props.title, artist=props.artist, paused=not playing(session),
                    time=min(position, length), length=length,
                    art=f"/art/{art['id']}?k={KEY}" if art["data"] else "")
    now = info


async def command(do, value):
    if do == "volume":
        speaker.SetMasterVolumeLevelScalar(value / 100, None)
        speaker.SetMute(0, None)
        return
    session, _ = await choose_session()
    if not session:
        return
    if do == "toggle":
        await session.try_toggle_play_pause_async()
    elif do == "next":
        await session.try_skip_next_async()
    elif do == "prev":
        await session.try_skip_previous_async()
    elif do == "seek":
        await session.try_change_playback_position_async(int(value * 10_000_000))


async def time_up(mute):
    global muted_by_us
    for session in (await choose_session())[1]:
        await session.try_pause_async()
    if mute:  # catches sites that ignore media controls
        speaker.SetMute(1, None)
        muted_by_us = True


async def unmute():
    global muted_by_us
    if muted_by_us:
        speaker.SetMute(0, None)
        muted_by_us = False


async def poll():
    while True:
        try:
            await refresh()
        except Exception:
            pass  # a player closed mid-read; try again
        await asyncio.sleep(1)


def media_thread():
    global speaker
    comtypes.CoInitializeEx(0)
    device = AudioUtilities.GetSpeakers()
    speaker = getattr(device, "EndpointVolume", None) or device.Activate(
        IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)
    asyncio.set_event_loop(loop)
    loop.create_task(poll())
    loop.run_forever()


def same_song(a, b):
    def plain(title):  # drop "(feat. ...)", "[Official Video]" and punctuation
        short = re.sub(r"\(.*?\)|\[.*?\]|\b(feat|ft)\b\.?.*", "", title.lower())
        return re.sub(r"\W+", "", short) or re.sub(r"\W+", "", title.lower())
    x, y = plain(a), plain(b)
    return bool(x and y) and (x.startswith(y) or y.startswith(x))


def view():
    live = [st for st, seen in list(tabs.values()) if time.time() - seen < 150]
    title = now.get("title")
    matches = [st for st in live if not title or same_song(title, st.get("title", ""))]
    tab = next((st for st in matches if not st.get("paused")), matches[0] if matches else None)
    tab = next((st for st in live if chosen_tab is not None and st.get("tab") == chosen_tab), tab)
    if tab and chosen_tab is None:
        last_match[:] = [tab.get("tab"), time.time()]
    elif not tab and time.time() - last_match[1] < 6:
        tab = next((st for st in live if st.get("tab") == last_match[0]), None)
    note = "" if tab else ("Up next is for YouTube Music. Refresh its tab if you are using it."
                           if not live else "Press F5 on the YouTube Music tab that is playing.")
    shown = tab.get("tab") if tab else None
    found = {}
    for tab_list, seen in list(browsers.values()):
        if time.time() - seen < 40:
            found.update({t["id"]: {**t, "seen": seen} for t in tab_list})
    fresh = any(time.time() - seen < 40 for _, seen in list(browsers.values()))
    states = {st.get("tab"): st for st in live}
    players = []
    for t in (found[k] for k in sorted(found)):
        st = states.get(t["id"])
        age = 0 if t.get("paused", True) else time.time() - t.get("seen", time.time())
        players.append({"length": t.get("length", 0), "ad": t.get("ad", False), "video": t.get("video"), "time": t.get("time", 0) + age, "paused": t.get("paused", True),
                        "id": t["id"], "kind": "tab", "site": t["site"], "control": bool(st),
                        "title": (st or {}).get("title") or re.sub(r"^\(\d+\)\s*", "", t["title"]),
                        "playing": not st.get("paused") if st else t["audible"],
                        "selected": t["id"] == shown})
    others = {x["name"]: x["id"] for x in sources
              if re.search("spotify|apple music|itunes|vlc|zune|media player|foobar|aimp", x["name"], re.I)}
    for name in apps:  # running, but nothing loaded yet
        if not any(name.replace(" ", "").lower() in o.replace(" ", "").lower() for o in others):
            others[name] = None
    for name, ident in others.items():
        players.append({"id": ident, "kind": "app", "site": name, "control": bool(ident),
                        "title": "", "playing": False, "selected": picked == ident})
    warn = ""
    if any(st.get("v") != 8 for st in live):
        warn = f"Old extension running. Reload it in brave://extensions. It must load from: {HERE / 'MusicRemoteExtension'}"
    if not tab and any(x["playing"] and x["site"] == "YouTube" for x in players):
        note = "Up next is only available for YouTube Music."
    tube = next((x for x in players if x["site"] == "YouTube" and x["id"] == chosen_tab), None)
    if not tube and chosen_tab is None and not any(x["playing"] and x["site"] == "YouTube Music" for x in players):
        tube = next((x for x in players if x["site"] == "YouTube" and x["playing"] and x["video"]), None)
    base = tab or now
    if tube:
        for x in players:
            x["selected"] = x["id"] == tube["id"]
        note = "Up next is only available for YouTube Music."
        base = {"yt": tube["id"], "title": re.sub(r" - YouTube$", "", tube["title"]), "artist": "YouTube",
                "time": tube["time"], "length": tube["length"], "paused": tube["paused"], "queue": [],
                "art": f"https://i.ytimg.com/vi/{tube['video']}/hqdefault.jpg" if tube["video"] else ""}
    return {**base, "warn": warn, "manual": chosen_tab is not None, "note": note, "players": players, "scanning": fresh, "volume": now.get("volume", 50), "sources": sources,
            "source": picked, "lid": lid_info()}


def watch_apps():
    while True:
        out = subprocess.run(["tasklist"], capture_output=True, text=True, errors="ignore",
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout.lower()
        apps[:] = [name for exe, name in (("spotify.exe", "Spotify"), ("applemusic.exe", "Apple Music"))
                   if exe in out]
        time.sleep(5)


threading.Thread(target=watch_apps, daemon=True).start()
threading.Thread(target=media_thread, daemon=True).start()
threading.Thread(target=watch, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # no console under pythonw

    def reply(self, body, kind="application/json", code=200):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        given = parse_qs(urlsplit(self.path).query).get("k", [""])[0]
        cookie = SimpleCookie(self.headers.get("Cookie", "")).get("k")
        return same(given, KEY) or bool(cookie and same(cookie.value, KEY))

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        if getattr(self, "new_cookie", False):
            self.send_header("Set-Cookie", f"k={KEY}; HttpOnly; SameSite=Lax; Max-Age=31536000; Path=/")
        super().end_headers()

    def do_GET(self):
        if not self.allowed():
            return self.reply("no", "text/plain", 403)
        if self.path.startswith("/state"):
            return self.reply(json.dumps(view()))
        if self.path.startswith("/art/"):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            return self.wfile.write(art["data"])
        self.new_cookie = True
        self.reply(PAGE.replace("VERSION_HERE", VERSION), "text/html")

    def do_POST(self):
        global picked, chosen_tab
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 <= size <= 1_000_000:
                raise ValueError
            body = json.loads(self.rfile.read(size) or "{}")
        except ValueError:
            return self.reply("bad request", "text/plain", 400)
        if self.path == "/sync" and same(self.headers.get("X-Sync", ""), SYNC):
            with lock:
                if "open" in body:
                    browsers[body.get("who")] = (body["open"], time.time())
                    mine = {t["id"] for t in body["open"]}
                    out = [c for t, c in commands if c.get("do") in ("focus", "vtoggle", "vseek", "vnext", "vprev", "vplay", "vpause") and c.get("value") in mine]
                    commands[:] = [x for x in commands if x[1] not in out]
                    out = out + [{"do": "mute", "value": [t for t, at in list(quiet.items())
                                                         if t in mine and time.time() - at < 20]}]
                    old = body.get("ext")
                    if old and old != MANIFEST["version"] and reloads.get(old, 0) < 2:  # never loop
                        reloads[old] = reloads.get(old, 0) + 1
                        out.append({"do": "reload"})
                    return self.reply(json.dumps(out))
                tab = body.get("tab")
                tabs[tab] = (body, time.time())
                # only hand over commands for tabs in this same browser
                mine = {t["id"] for t in browsers.get(body.get("who"), ([], 0))[0]} | {tab}
                out = [c for t, c in commands if c.get("do") not in ("focus", "vtoggle", "vseek", "vnext", "vprev", "vplay", "vpause") and c.get("tab", t) in mine]
                commands[:] = [x for x in commands if x[1] not in out]
            return self.reply(json.dumps(out))
        if self.path.startswith("/cmd") and self.allowed():
            if body.get("do") == "settings":
                apply_settings(body["value"])
            elif body.get("do") in ("focus", "vtoggle", "vplay", "vpause"):  # any reporting tab can carry this out
                with lock:
                    commands.append(("any", body))
            elif body.get("do") == "quiet":
                quiet[body["value"]] = time.time()
            elif body.get("do") == "unquiet":
                quiet.clear()
            elif body.get("do") == "source":
                picked, chosen_tab = body["value"], None
            elif body.get("do") == "select":
                chosen_tab = body["value"]
            else:
                shown = view()
                if shown.get("yt") and body.get("do") in ("toggle", "seek", "next", "prev"):
                    with lock:
                        commands.append(("any", {"do": "v" + body["do"], "value": shown["yt"],
                                                 "at": body.get("value")}))
                elif body.get("do") != "volume" and shown.get("tab") is not None:  # that tab only
                    with lock:
                        commands.append(("any", {**body, "tab": shown["tab"]}))
                        if body["do"] == "pick" or (body["do"] == "toggle" and shown.get("paused")):
                            for other in list(tabs):  # only one player at a time
                                if other != shown["tab"]:
                                    commands.append(("any", {"do": "pause", "tab": other}))
                else:
                    media(command(body["do"], body.get("value")))
            return self.reply("[]")
        self.reply("no", "text/plain", 403)


def my_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return socket.gethostbyname(socket.gethostname())


ext = HERE / "MusicRemoteExtension"
ext.mkdir(exist_ok=True)
(ext / "manifest.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
(ext / "background.js").write_text(
    BACKGROUND.replace("PLAYER_URL", f"http://127.0.0.1:{PORT}/?k={KEY}").replace("SYNC_TOKEN", SYNC).replace("SYNC_PORT", str(PORT)), encoding="utf-8")
(ext / "content.js").write_text(CONTENT, encoding="utf-8")

def register_launcher():
    """Tell Brave, Chrome and Edge how to start this app."""
    bat = HERE / "native_host.bat"
    bat.write_text("@" + " ".join(f'"{x}"' for x in SELF) + " --launch\n", encoding="mbcs")
    host = HERE / "native_host.json"
    host.write_text(json.dumps({"name": "com.musicremote.launcher", "description": "Starts Music Remote",
                                "path": str(bat), "type": "stdio",
                                "allowed_origins": ["chrome-extension://cgcgbbcknnhcnpkbedllmgnpcbmekccg/"]}), encoding="utf-8")
    for vendor in (r"Google\Chrome", r"BraveSoftware\Brave-Browser", r"Microsoft\Edge"):
        name = rf"Software\{vendor}\NativeMessagingHosts\com.musicremote.launcher"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, name) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, str(host))


register_launcher()
server = ThreadingHTTPServer(("0.0.0.0" if ALLOW_WIFI.exists() else "127.0.0.1", PORT), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()

def tailscale_ip():  # Tailscale addresses start with 100.
    ips = socket.gethostbyname_ex(socket.gethostname())[2]
    return next((i for i in ips if i.startswith("100.")), None)


def address(ip):
    return f"http://{ip}:{PORT}/?k={KEY}"


def message(text):
    C.windll.user32.MessageBoxW(0, text, "Music Remote", 0x40040)


def open_youtube_music():
    for root in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        exe = Path(os.environ.get(root, "")) / "BraveSoftware/Brave-Browser/Application/brave.exe"
        if exe.is_file():
            subprocess.Popen([str(exe), "https://music.youtube.com"])
            return
    webbrowser.open("https://music.youtube.com")


def brave_running():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq brave.exe"], capture_output=True,
                         text=True, errors="ignore", creationflags=subprocess.CREATE_NO_WINDOW)
    return "brave.exe" in out.stdout.lower()


def tailscale(*args):
    exe = Path(os.environ.get("PROGRAMFILES", "")) / "Tailscale/tailscale.exe"
    return subprocess.run([str(exe) if exe.is_file() else "tailscale", *args], capture_output=True,
                          text=True, errors="ignore", timeout=20,
                          creationflags=subprocess.CREATE_NO_WINDOW)


def phone_address():
    try:  # HTTPS inside your own Tailscale network
        done = tailscale("serve", "--bg", str(PORT))
        if done.returncode:
            raise OSError(done.stderr or done.stdout)
        name = json.loads(tailscale("status", "--json").stdout)["Self"]["DNSName"].rstrip(".")
        text = f"Secure (Tailscale on both):\nhttps://{name}/?k={KEY}"
    except subprocess.TimeoutExpired:
        text = f"Tailscale is waiting. Run in Command Prompt:\n  tailscale serve --bg {PORT}\nand follow its link to enable HTTPS."
    except Exception as error:
        text = f"Tailscale HTTPS is not available:\n{error}"
    if ALLOW_WIFI.exists():
        text += f"\n\nSame Wi-Fi (NOT encrypted):\n{address(my_ip())}"
    message(text + "\n\nTip: press Ctrl+C to copy this whole box.")


def toggle_wifi(*_):
    ALLOW_WIFI.unlink() if ALLOW_WIFI.exists() else ALLOW_WIFI.write_text("on")
    message("Quit and start Music Remote again for this to take effect.")


def new_key(icon, _item):
    (HERE / "remote_key.txt").unlink(missing_ok=True)
    message("Old phone links stop working. Start Music Remote again, reload the extension, "
            "then get the new phone address.")
    icon.stop()


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def starts_with_windows(*_):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "MusicRemote")
        return True
    except OSError:
        return False


def toggle_startup(*_):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if starts_with_windows():
            winreg.DeleteValue(k, "MusicRemote")
        else:
            winreg.SetValueEx(k, "MusicRemote", 0, winreg.REG_SZ,
                              " ".join(f'"{x}"' for x in SELF))


def mode_item(label, mode):
    def pick(icon, _item):
        apply_settings({"mode": mode, "minutes": cfg["minutes"], "sleep": cfg["sleep"]})
        if cfg["error"]:
            message(cfg["error"])
    return Item(label, pick, radio=True, checked=lambda _: cfg["mode"] == mode)


# ---------- Updates from GitHub Releases ----------
RELEASES = "https://api.github.com/repos/Davemode254/music-remote/releases/latest"
update = None  # the newer release, once one is found


def number(version):
    return tuple(int(n) for n in re.findall(r"\d+", version))


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "MusicRemote/" + VERSION})
    with urllib.request.urlopen(request, timeout=60) as reply:
        return reply.read()


def check_for_update():
    global update
    release = json.loads(fetch(RELEASES))
    if number(release["tag_name"]) <= number(VERSION):
        return None
    asset = next(a for a in release["assets"] if a["name"] == "MusicRemoteSetup.exe")
    update = {"version": release["tag_name"].lstrip("v"), "url": asset["browser_download_url"],
              "digest": asset.get("digest") or "", "page": release["html_url"]}
    return update


def install_update(icon):
    if not getattr(sys, "frozen", False):  # running as a script: just show the release
        return webbrowser.open(update["page"])
    data = fetch(update["url"])
    if update["digest"] != "sha256:" + hashlib.sha256(data).hexdigest():
        return message("The download did not match GitHub's checksum, so it was not installed.")
    setup = Path(tempfile.gettempdir()) / "MusicRemoteSetup.exe"
    setup.write_bytes(data)
    script = setup.with_suffix(".bat")  # waits for this app to close, then installs
    script.write_text(f'@ping -n 4 127.0.0.1 >nul\n@"{setup}" /SILENT /SUPPRESSMSGBOXES /NORESTART\n',
                      encoding="mbcs")
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    subprocess.Popen(["cmd", "/c", str(script)], creationflags=subprocess.CREATE_NO_WINDOW)
    icon.stop()


def update_clicked(icon, _item):
    try:
        if not (update or check_for_update()):
            return message(f"You have the newest version ({VERSION}).")
        answer = C.windll.user32.MessageBoxW(0, f"Install version {update['version']} now?",
                                             "Music Remote", 0x40024)
        if answer == 6:  # Yes
            install_update(icon)
    except Exception as error:
        message(f"Could not update:\n{error}")


def watch_updates(icon):
    icon.visible = True
    while True:
        try:
            if check_for_update():
                icon.update_menu()
                icon.notify(f"Version {update['version']} is ready. Right-click the icon to install.",
                            "Music Remote")
                return
        except Exception:
            pass  # offline, or nothing released yet
        time.sleep(6 * 3600)


# ---------- Island: a small always-on-top player ----------
ISLAND_OFF = HERE / "no_island.txt"
SHOW_IN_BROWSER = HERE / "show_in_browser.txt"  # present = keep the island visible while a browser is in front
ISLAND_LOG = HERE / "island_error.log"


def island_call(path, body=None):  # talk to our own server, so routing is the same as the web player
    url = f"http://127.0.0.1:{PORT}{path}?k={KEY}"
    data = None if body is None else json.dumps(body).encode()
    with urllib.request.urlopen(url, data, timeout=3) as reply:
        return json.loads(reply.read() or "null")


BROWSERS = {"brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe"}


_user32, _kernel = C.WinDLL("user32"), C.WinDLL("kernel32")
_user32.GetForegroundWindow.restype = W.HWND
_user32.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
_kernel.OpenProcess.restype = W.HANDLE
_kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
_kernel.CloseHandle.argtypes = [W.HANDLE]


def browser_in_front():
    user32, kernel = _user32, _kernel
    pid = W.DWORD()
    user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), C.byref(pid))
    process = kernel.OpenProcess(0x1000, False, pid.value)
    if not process:
        return False
    name, length = C.create_unicode_buffer(520), W.DWORD(520)
    found = kernel.QueryFullProcessImageNameW(process, 0, name, C.byref(length))
    kernel.CloseHandle(process)
    return bool(found) and os.path.basename(name.value).lower() in BROWSERS


def cover_colours(cover):
    """Three bright colours that belong to this album cover."""
    small = cover.convert("RGB").resize((48, 48)).quantize(8).convert("RGB")
    found = [(colorsys.rgb_to_hsv(*(c / 255 for c in rgb)), count) for count, rgb in small.getcolors(2304)]
    found.sort(key=lambda f: f[1] * (0.05 + f[0][1] * f[0][2]), reverse=True)
    picks = [f[0] for f in found[:3]]
    picks += [picks[0]] * (3 - len(picks))
    colours = []
    for i, (h, sat, _) in enumerate(picks):
        sat = 0.15 if sat < 0.12 else max(0.55, min(sat, 0.85))  # grey covers stay silvery
        rgb = colorsys.hsv_to_rgb(h, sat, 1.0 - i * 0.08)
        colours.append("#%02x%02x%02x" % tuple(int(c * 255) for c in rgb))
    return colours


def frosted(cover, w, h, radius, soft=None):
    """The cover blurred into glass, cut to the island's shape."""
    if soft is None:
        soft = cover.convert("RGB").resize((24, 24)).filter(ImageFilter.GaussianBlur(3))
    soft = soft.resize((w, h), Image.BICUBIC)
    soft = Image.blend(soft, Image.new("RGB", (w, h), (12, 12, 18)), 0.5)
    shape = Image.new("1", (w, h), 0)
    ImageDraw.Draw(shape).rounded_rectangle((0, 0, w - 1, h - 1), radius, fill=1)
    out = Image.new("RGB", (w, h), (1, 2, 3))  # the see-through colour
    out.paste(soft, (0, 0), shape)
    ImageDraw.Draw(out).rounded_rectangle((0, 0, w - 1, h - 1), radius, outline=(120, 120, 135))
    return out


def log_island(text):
    """Write a problem to island_error.log, keeping the file small."""
    try:
        if ISLAND_LOG.exists() and ISLAND_LOG.stat().st_size > 200_000:
            ISLAND_LOG.write_text("")
        with open(ISLAND_LOG, "a", encoding="utf-8") as log:
            log.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


def run_island():
    """Start the island, and record why if it cannot start at all."""
    import traceback
    try:
        island()
    except Exception:
        log_island("The island stopped:\n" + traceback.format_exc())


def island():
    import math
    import tkinter as tk
    from PIL import ImageTk
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    hole = "#010203"  # this colour is see-through, which gives rounded corners
    root.configure(bg=hole)  # new window area shows this (see-through) instead of Windows' light grey
    try:
        root.attributes("-transparentcolor", hole)
    except tk.TclError:
        pass
    small, wide = (100, 18), 430
    state, spots = {}, []  # spots: clickable areas (x0, y0, x1, y1, click, double)
    size = [float(small[0]), float(small[1])]
    centre = [root.winfo_screenwidth() // 2, 2]
    opened, listing, away, phase = [False], [False], [0.0], [0.0]
    canvas = tk.Canvas(root, bg=hole, highlightthickness=0)
    canvas.pack(fill="both", expand=True)

    look = {"url": None, "cover": Image.new("RGB", (8, 8), (30, 24, 48)), "id": 0,
            "colours": ["#a78bfa", "#22d3ee", "#f472b6"]}

    def load_cover(url):
        if url == look["url"] or not url:
            return
        look["url"] = url
        full = f"http://127.0.0.1:{PORT}{url}" if url.startswith("/") else url
        cover = Image.open(io.BytesIO(fetch(full))).convert("RGB")
        soft = cover.resize((24, 24)).filter(ImageFilter.GaussianBlur(3))
        mean = cover.resize((1, 1)).getpixel((0, 0))
        look.update(cover=cover, soft=soft, colours=cover_colours(cover), id=look["id"] + 1,
                    flat="#%02x%02x%02x" % tuple((c + 12) // 2 for c in mean))

    # the loudness of whatever Windows is playing drives the light
    beat = {"meter": None, "checked": 0.0, "level": 0.0, "top": 0.1, "usual": 0.0, "pulse": 0.0}
    try:
        comtypes.CoInitialize()
    except OSError:
        pass

    def listen():
        try:
            if time.monotonic() - beat["checked"] > 5:  # follows a change of headphones
                beat["checked"] = time.monotonic()
                device = AudioUtilities.GetSpeakers()
                beat["meter"] = getattr(device, "_dev", device).Activate(
                    IAudioMeterInformation._iid_, CLSCTX_ALL, None).QueryInterface(IAudioMeterInformation)
            peak = beat["meter"].GetPeakValue()
        except Exception:
            peak = 0.3  # no meter: a gentle steady wave
        beat["top"] = max(peak, beat["top"] * 0.995, 0.05)  # adapts to quiet and loud songs
        loud = peak / beat["top"]
        if loud > beat["usual"] * 1.18 and loud > 0.45:
            beat["pulse"] = 1.0
        beat["pulse"] *= 0.82
        beat["usual"] += (loud - beat["usual"]) * 0.08
        beat["level"] = loud if loud > beat["level"] else beat["level"] * 0.8 + loud * 0.2

    def poll():
        while True:
            try:
                state.update(island_call("/state"))
                load_cover(state.get("art") or "")
            except Exception:
                pass
            time.sleep(1)

    def send(do, value=None):
        def work():
            try:
                island_call("/cmd", {"do": do, "value": value})
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def pick(player):
        if player["kind"] == "app":
            if player["id"]:
                send("source", player["id"])
        elif player["site"] == "YouTube" or (player["site"] == "YouTube Music" and player["control"]):
            send("select", player["id"])
        else:
            send("focus", player["id"])

    def short(text, length):
        return text if len(text) <= length else text[:length - 1] + "\u2026"

    def text(x, y, words, size_, colour="white", anchor="w"):
        canvas.create_text(x, y, text=words, fill=colour, anchor=anchor, font=("Segoe UI", size_))

    painted = {"cache": {}, "image": None}

    def pill(w, h, r, settled):
        if settled:  # full frosted look, built once per size and cover
            key = (look["id"], w, h)
            if key not in painted["cache"]:
                if len(painted["cache"]) > 12:
                    painted["cache"].clear()
                painted["cache"][key] = ImageTk.PhotoImage(frosted(look["cover"], w, h, r, look.get("soft")))
            painted["image"] = painted["cache"][key]  # keep a reference so Tk does not drop it
            canvas.create_image(0, 0, image=painted["image"], anchor="nw")
        else:  # cheap rounded shape while the island is moving
            x2, y2 = w - 1, h - 1
            r = min(r, x2 // 2, y2 // 2)
            pts = [r, 0, r, 0, x2 - r, 0, x2 - r, 0, x2, 0, x2, r, x2, r, x2, y2 - r, x2, y2 - r,
                   x2, y2, x2 - r, y2, x2 - r, y2, r, y2, r, y2, 0, y2, 0, y2 - r, 0, y2 - r,
                   0, r, 0, r, 0, 0]
            canvas.create_polygon(pts, smooth=True, fill=look.get("flat", "#1a1a24"), outline="#787887")

    def waves(left, right, middle, height, playing):
        force = 0.2 + 0.8 * beat["level"] + 0.5 * beat["pulse"]
        for colour, speed, turns, strength in zip(look["colours"], (1.0, 1.4, 0.7), (2.0, 3.0, 2.5),
                                                  (1.0, 0.75, 0.55)):
            points = []
            for i in range(41):
                t = i / 40
                swing = height * strength * force * math.sin(math.pi * t) if playing else 0.6
                points += [left + (right - left) * t,
                           middle + swing * math.sin(turns * math.tau * t + phase[0] * speed)]
            canvas.create_line(*points, fill=colour, width=2 + round(beat["pulse"]) if playing else 2, smooth=True)

    def open_page():
        webbrowser.open(address("127.0.0.1"))

    def contents(w, players):
        spots.append((0, 0, w, 52, None, open_page))  # double-click anywhere on top
        text(22, 18, short(state.get("title") or "Nothing playing", 30), 10)
        text(22, 36, short(state.get("artist") or "Double-click to open the player", 36), 8, "#9a9aa5")

        def button(x, sign, action, size_=15):
            text(x, 26, sign, size_, anchor="center")
            spots.append((x - 18, 6, x + 18, 46, action, None))

        def flip():
            listing[0] = not listing[0]
        button(285, "\u23EE", lambda: send("prev"))
        button(322, "\u25B6" if state.get("paused", True) else "\u23F8", lambda: send("toggle"))
        button(359, "\u23ED", lambda: send("next"))
        button(400, "\u25B4" if listing[0] else "\u25BE", flip, 16)
        if not listing[0]:
            return
        for i, player in enumerate(players):
            y = 68 + i * 30
            label = ("\u25B6  " if player["playing"] else "\u266A  ") + player["site"]
            if player["title"]:
                label += " \u00B7 " + player["title"]
            text(22, y, short(label, 52), 9, "#b9a6ff" if player["selected"] else "white")
            focus = (lambda x=player: send("focus", x["id"])) if player["kind"] == "tab" else None
            spots.append((10, y - 14, w - 10, y + 14, lambda x=player: pick(x), focus))

    def hit(e, double):
        for x0, y0, x1, y1, click, twice in reversed(spots):
            action = twice if double else click
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                if action:
                    action()
                    return
        if not opened[0]:
            opened[0] = True

    canvas.bind("<Button-1>", lambda e: hit(e, False))
    canvas.bind("<Double-Button-1>", lambda e: hit(e, True))

    shown, lifted, last_geo = [True], [0.0], [None]

    def frame():
        # never let one error kill the island: log it and keep the loop alive
        try:
            delay = draw()
        except Exception:
            import traceback
            log_island(traceback.format_exc())
            delay = 500
        root.after(delay, frame)

    def draw():
        try:
            hidden = ISLAND_OFF.exists() or (not SHOW_IN_BROWSER.exists() and browser_in_front())
        except Exception:
            hidden = ISLAND_OFF.exists()
        if hidden:
            if shown[0]:
                root.withdraw()
                shown[0] = False
            opened[0], listing[0] = False, False
            size[:] = [float(small[0]), float(small[1])]
            last_geo[0] = None
            return 300
        if not shown[0]:
            root.deiconify()
            shown[0], lifted[0] = True, 0.0
        if time.monotonic() - lifted[0] > 2:  # Windows can drop "topmost" after hide/show or Win+D
            root.attributes("-topmost", True)
            lifted[0] = time.monotonic()
        players = state.get("players", [])
        playing = bool(state.get("title")) and not state.get("paused", True)
        # open when the mouse is on it, close shortly after it leaves
        full = 52 + (len(players) * 30 + 8 if listing[0] else 0)
        px, py = root.winfo_pointerxy()
        ref_w, ref_h = (wide, full) if opened[0] else small  # the target size, so animating never flips it
        inside = abs(px - centre[0]) <= ref_w / 2 + 4 and centre[1] - 4 <= py <= centre[1] + ref_h + 4
        if inside:
            opened[0], away[0] = True, 0.0
        elif opened[0]:
            away[0] = away[0] or time.monotonic()
            if time.monotonic() - away[0] > 0.6:
                opened[0], listing[0] = False, False
                away[0] = 0.0
        goal = (wide, full) if opened[0] else small
        for i in (0, 1):
            step = goal[i] - size[i]
            size[i] = goal[i] if abs(step) < 1 else size[i] + step * 0.45
        w, h = round(size[0]), round(size[1])
        moving = [w, h] != list(goal)
        canvas.delete("all")
        spots.clear()
        pill(w, h, min(h // 2, 24), not moving)
        if playing:
            listen()
        phase[0] += 0.12 + 0.25 * beat["level"]
        if w <= small[0] + 20:
            waves(8, w - 8, h / 2, 6, playing)
        else:  # the window clips whatever does not fit yet, so it grows with its contents in place
            contents(w, players)
            waves(22, max(40, min(250, w - 20)), 49, 3, playing)
        geo = f"{w}x{h}+{centre[0] - w // 2}+{centre[1]}"
        if geo != last_geo[0]:  # only touch the window when its size or place changed
            root.geometry(geo)
            last_geo[0] = geo
        root.update_idletasks()
        return 30 if playing or moving or opened[0] else 120

    threading.Thread(target=poll, daemon=True).start()
    frame()
    root.mainloop()


def toggle_island(*_):
    ISLAND_OFF.unlink() if ISLAND_OFF.exists() else ISLAND_OFF.write_text("off")


def toggle_show_in_browser(*_):
    SHOW_IN_BROWSER.unlink() if SHOW_IN_BROWSER.exists() else SHOW_IN_BROWSER.write_text("on")


threading.Thread(target=run_island, daemon=True).start()

picture = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
draw = ImageDraw.Draw(picture)
draw.ellipse((0, 0, 63, 63), fill=(124, 92, 255))
draw.polygon([(24, 17), (24, 47), (48, 32)], fill="white")

menu = Menu(
    Item("Open player and settings", lambda *_: webbrowser.open(address("127.0.0.1")), default=True),
    Item("Open YouTube Music", lambda *_: open_youtube_music()),
    Item("Phone address (secure)", lambda *_: phone_address()),
    Item("Allow same Wi-Fi (not encrypted)", toggle_wifi, checked=lambda _: ALLOW_WIFI.exists()),
    Item("New phone key", new_key),
    Menu.SEPARATOR,
    mode_item("Keep playing", "keep"),
    mode_item("Sleep timer", "timer"),
    mode_item("Off (normal lid)", "off"),
    Menu.SEPARATOR,
    Item("Open extension folder", lambda *_: os.startfile(HERE / "MusicRemoteExtension")),
    Item("Show island", toggle_island, checked=lambda _: not ISLAND_OFF.exists()),
    Item("Show island in browser", toggle_show_in_browser, checked=lambda _: SHOW_IN_BROWSER.exists()),
    Item("Start with Windows", toggle_startup, checked=starts_with_windows),
    Item(lambda _: f"Update to {update['version']}" if update else "Check for updates", update_clicked),
    Item("Quit", lambda icon, _: icon.stop()),
)

try:
    pystray.Icon("MusicRemote", picture, "Music Remote", menu).run(
        setup=lambda icon: threading.Thread(target=watch_updates, args=(icon,), daemon=True).start())
    # (watch_updates makes the icon visible)
finally:
    restore_lid()
