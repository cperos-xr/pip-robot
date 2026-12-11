// The robot's touchscreen in a web browser ("virtual CYD"). It does what firmware/cyd_dashboard does on the real
// screen and speaks its protocol (knowledge/manual/screen.md) over a WebSocket to roboos/webscreen.py.
// Drawn in logical pixels: the short side of the screen is 240 (landscape) or 320 (portrait) of them, the long side
// whatever the phone's shape gives, so the face, menu and buttons fill the whole screen in either orientation.
// RoboOS still draws 320 x 220 (the CYD's size): it is shown at a whole number of screen pixels per pixel (sharp),
// with a game pad in the space left over.
// On a phone it also lends the robot the phone's camera, microphone, motion sensor and battery.
'use strict';

const W = 320, H = 240, BAR = 20, DW = 320, DH = 220;   // the CYD screen RoboOS draws for (DW x DH under the bar)
let LW = W, LH = H, CW = DW, CH = DH;                     // this screen in logical px, and its area under the bar
const FW = 'roboos-web', VER = '1.0.0', BUILD = '__BUILD__';   // BUILD: filled in by webscreen.py
const MOODS = ['idle', 'happy', 'curious', 'thinking', 'warning', 'sleepy', 'surprised', 'sad', 'booting', 'love'];
const hex = n => '#' + n.toString(16).padStart(6, '0');
// the firmware's themes: bg panel panel2 line text dim accent btn sel ok warn bad gray blue; eyes: idle happy sad warning thinking love sleepy
const THEMES = [
  ['Original', 0x000000, 0x161B26, 0x232B3B, 0x3A4458, 0xE8ECF4, 0x8A94A8, 0x00D0FF, 0x1F6FEB, 0x1F4F8B, 0x30D158, 0xFFB020, 0xFF453A, 0x5A6478, 0x3D8BFF,
   [0x00D8FF, 0x40F0B0, 0x4080FF, 0xFFA020, 0xB080FF, 0xFF5090, 0x0090B0]],
  ['Light', 0xF0F2F6, 0xFFFFFF, 0xDDE3EC, 0xB8C2D0, 0x18202C, 0x5A6474, 0x0A6FD6, 0x1F6FEB, 0xBBD3FF, 0x1E9E44, 0xC77700, 0xD32F2F, 0x98A2B0, 0x1F6FEB,
   [0x2F80FF, 0x22C55E, 0x6366F1, 0xF59E0B, 0xA855F7, 0xEC4899, 0x1E5BB8]],
  ['Dark', 0x1E1E1E, 0x252526, 0x333337, 0x4A4A4A, 0xD4D4D4, 0x8A8A8A, 0x3794FF, 0x0E639C, 0x264F78, 0x89D185, 0xCCA700, 0xF14C4C, 0x6E6E6E, 0x3794FF,
   [0x4FC1FF, 0x89D185, 0x3794FF, 0xCCA700, 0xC586C0, 0xF48771, 0x2C6D9E]],
  ['Solarized Dark', 0x002B36, 0x073642, 0x0B4350, 0x285A66, 0x93A1A1, 0x657B83, 0x2AA198, 0x268BD2, 0x0F5566, 0x859900, 0xB58900, 0xDC322F, 0x586E75, 0x268BD2,
   [0x2AA198, 0x859900, 0x268BD2, 0xB58900, 0x6C71C4, 0xD33682, 0x1A6E68]],
  ['Darcula', 0x2B2B2B, 0x313335, 0x3C3F41, 0x55595C, 0xA9B7C6, 0x808080, 0xCC7832, 0x3592C4, 0x214283, 0x6A8759, 0xBBB529, 0xBC3F3C, 0x5E6060, 0x6897BB,
   [0xCC7832, 0x6A8759, 0x6897BB, 0xBBB529, 0x9876AA, 0xC77DBB, 0x8A5A2A]],
  ['Monokai', 0x272822, 0x2F302A, 0x3E3D32, 0x57564A, 0xF8F8F2, 0x8F8B76, 0x66D9EF, 0xAE81FF, 0x49483E, 0xA6E22E, 0xFD971F, 0xF92672, 0x75715E, 0x66D9EF,
   [0xA6E22E, 0xE6DB74, 0x66D9EF, 0xFD971F, 0xAE81FF, 0xF92672, 0x5A8A1E]],
];
let C = {};
function applyTheme(i) {
  const t = THEMES[i] || THEMES[0];
  const k = ['name', 'bg', 'panel', 'panel2', 'line', 'text', 'dim', 'accent', 'btn', 'sel', 'ok', 'warn', 'bad', 'gray', 'blue'];
  C = {};
  k.forEach((n, j) => { C[n] = j ? hex(t[j]) : t[0]; });
  C.eyes = t[15].map(hex);
}

// ------------------------------------------------------------------ settings (kept in the browser, like the CYD's NVS)
const S = Object.assign({bright: 200, autob: false, vol: 2, theme: 0, rot180: false, invert: false, st7789: false,
                         orient: 'auto', sharp: true, upauto: true},
                        JSON.parse(localStorage.getItem('cyd_set') || '{}'));
const saveSettings = () => localStorage.setItem('cyd_set', JSON.stringify(S));
applyTheme(S.theme);

// ------------------------------------------------------------------ canvas
const cv = document.getElementById('scr');
const ctx = cv.getContext('2d');
let scale = 1, rot = 0, L = {};
const ORIENTS = ['auto', 'landscape', 'portrait'];
// the Rotate tile steps through these: each screen orientation turned by gravity (upauto, the default), then the same
// three fixed upright, then fixed turned 180 (for a phone whose motion sensor cannot be trusted)
const ORIENT_STEPS = ORIENTS.map(o => [o, 'auto']).concat(ORIENTS.map(o => [o, false]), ORIENTS.map(o => [o, true]));
const FLIP_WORD = '-flip';
// 90 when the browser's orientation is not the one chosen (not full screen, so it could not be locked): draw turned
function wantRot() {
  if (S.orient === 'auto') return 0;
  return (S.orient === 'portrait') !== (innerHeight > innerWidth) ? 90 : 0;
}
function resize() {
  const dpr = window.devicePixelRatio || 1;
  rot = wantRot();
  const vw = rot ? innerHeight : innerWidth, vh = rot ? innerWidth : innerHeight;
  cv.style.width = vw + 'px'; cv.style.height = vh + 'px';
  cv.width = Math.round(vw * dpr); cv.height = Math.round(vh * dpr);
  scale = Math.min(cv.width / W, cv.height / H);
  LW = cv.width / scale; LH = cv.height / scale;
  CW = LW; CH = LH - BAR;
  layout();
  applyDisplay();
}
const portraitLip = () => Math.round(CH * 0.07);   // the strip a phone holder covers at the bottom, upright or turned
const inR = (b, x, y) => !!b && x >= b.x && x < b.x + b.w && y >= b.y && y < b.y + b.h;
// where everything goes on this screen (content coordinates: 0..CW, 0..CH under the bar)
function layout() {
  const portrait = CH > CW * 1.1;
  L = {portrait};
  // face page: the face (drawn 320 x 194), what the robot says, TALK and MENU
  if (portrait) {
    const bh = Math.max(44, Math.min(68, CH * 0.11)), bw = (CW - 24) / 2;
    const sayH = Math.max(50, Math.min(130, CH * 0.2));
    // Pip Mobile stands in a holder that hides the bottom edge of the screen, whichever way up the phone is (upright
    // or turned by gravity). So TALK and MENU always sit at the top under the bar, above the face, and nothing to tap
    // goes in the bottom lip (owner 2026-12-10: the holder bar covered them once "up by gravity" kept it upright)
    const lip = portraitLip();
    L.talk = {x: 8, y: 8, w: bw, h: bh};
    L.menu = {x: CW - 8 - bw, y: 8, w: bw, h: bh};
    L.say = {x: 10, y: CH - lip - sayH - 8, w: CW - 20, h: sayH};
    const y0 = L.talk.y + bh + 6, area = L.say.y - 6 - y0, fs = Math.min(CW / 250, area / 194);
    L.face = {s: fs, x: (CW - 320 * fs) / 2, y: y0 + Math.max(0, (area - 194 * fs) / 2)};
  } else {
    const side = Math.min(120, (CW - 320) / 2);
    if (side >= 56) {                      // a wide screen: TALK and MENU are tall buttons either side of the face
      L.talk = {x: 6, y: 8, w: side - 12, h: CH - 16};
      L.menu = {x: CW - side + 6, y: 8, w: side - 12, h: CH - 16};
      const fw = CW - 2 * side, fs = Math.min(fw / 320, (CH - 26) / 194);
      L.say = {x: side, y: CH - 26, w: fw, h: 26};
      L.face = {s: fs, x: side + (fw - 320 * fs) / 2, y: Math.max(0, (CH - 26 - 194 * fs) / 2)};
    } else {                               // a 4:3 screen: the CYD's own layout
      L.talk = {x: 4, y: CH - 26, w: 66, h: 24};
      L.menu = {x: CW - 64, y: CH - 26, w: 60, h: 24};
      L.say = {x: 74, y: CH - 26, w: CW - 140, h: 26};
      const fs = Math.min(CW / 320, (CH - 26) / 194);
      L.face = {s: fs, x: (CW - 320 * fs) / 2, y: 0};
    }
  }
  // menu: the grid shape that gives the biggest tiles
  let g = null;
  for (let cols = 2; cols <= TILES.length; cols++) {
    const rows = Math.ceil(TILES.length / cols);
    const ts = Math.min((CW - 8) / (cols * 63), (CH - 8) / (rows * 72), 2.2);
    if (!g || ts > g.ts + 0.001) g = {cols, rows, ts};
  }
  g.x = (CW - g.cols * 63 * g.ts) / 2; g.y = Math.max(4, (CH - g.rows * 72 * g.ts) / 2);
  L.grid = g;
  // pictures, the camera and questions: the 320 x 220 box, as big as fits
  const bs = Math.min(CW / DW, CH / DH);
  L.box = {s: bs, x: (CW - DW * bs) / 2, y: (CH - DH * bs) / 2};
  L.ask = {s: Math.min(bs, 1.6)}; L.ask.x = (CW - DW * L.ask.s) / 2; L.ask.y = (CH - DH * L.ask.s) / 2;
  // RoboOS: a whole number of screen pixels per RoboOS pixel when sharp (no uneven pixels), at the top in portrait
  const fit = portrait ? Math.min(CW / DW, CH * 0.62 / DH) : Math.min(CW / DW, CH / DH);
  let k = fit * scale;
  if (S.sharp && k >= 1) k = Math.floor(k);
  const dw = DW * k / scale, dh = DH * k / scale;
  L.desk = {k, w: dw, h: dh, x: (CW - dw) / 2, y: portrait ? 0 : (CH - dh) / 2};
  // the game pad in the space RoboOS leaves: below it, clear of the holder's lip (portrait, see the face), or either side
  L.pad = [];
  if (portrait) {
    const top = L.desk.y + dh + 6, ph = CH - portraitLip() - top - 4;
    if (ph >= 90) padLayout({x: 0, y: top, w: CW / 2, h: ph}, {x: CW / 2, y: top, w: CW / 2, h: ph});
  } else if (L.desk.x >= 50) {
    padLayout({x: 0, y: 0, w: L.desk.x, h: CH}, {x: L.desk.x + dw, y: 0, w: CW - L.desk.x - dw, h: CH});
  }
}
// D-pad in area a, A/B with SELECT/START in area b. Keys go to RoboOS as {"t":"key","k":...,"e":"d|u"}
function padLayout(a, b) {
  const u = Math.min(a.w * 0.27, a.h * 0.2, 44), r = u * 0.58;
  const ax = a.x + a.w / 2, ay = a.y + a.h * 0.42;
  for (const [k, dx, dy, lab] of [['UP', 0, -1, '▲'], ['DOWN', 0, 1, '▼'], ['LEFT', -1, 0, '◀'], ['RIGHT', 1, 0, '▶']])
    L.pad.push({k, x: ax + dx * u, y: ay + dy * u, r, label: lab, round: false});
  const bx = b.x + b.w / 2, by = b.y + b.h * 0.42;
  L.pad.push({k: 'PAD_A', x: bx + u * 0.62, y: by - u * 0.42, r, label: 'A', round: true});
  L.pad.push({k: 'PAD_B', x: bx - u * 0.62, y: by + u * 0.42, r, label: 'B', round: true});
  const sy = Math.min(b.y + b.h - u * 0.5, by + u * 1.9);
  L.pad.push({k: 'PAD_SELECT', x: bx - u * 0.68, y: sy, r: u * 0.36, label: 'SELECT', pill: true});
  L.pad.push({k: 'PAD_START', x: bx + u * 0.68, y: sy, r: u * 0.36, label: 'START', pill: true});
}
const padAt = (x, y) => L.pad.find(b => Math.hypot(x - b.x, y - b.y) <= b.r * 1.25) || null;
function applyDisplay() {
  const f = [`brightness(${Math.max(0.15, S.bright / 255).toFixed(2)})`];
  if (S.invert) f.push('invert(1)');
  cv.style.filter = f.join(' ');
  cv.style.transformOrigin = '0 0';                 // turned: the canvas is drawn sideways and moved back on screen
  cv.style.transform = rot ? `translateX(${innerWidth}px) rotate(90deg)` : '';
}
addEventListener('resize', resize);

const desk = document.createElement('canvas');      // the RoboOS desktop as the computer sent it (320 x 240)
desk.width = W; desk.height = H;
const dctx = desk.getContext('2d');
let deskHasFrame = false;

// ------------------------------------------------------------------ state
const t0 = performance.now();
const now = () => performance.now();
let page = 'face', lastRx = 0, rxCount = 0, rxErr = 0, helloAcked = false;
let grav = null, upCand = null, upSince = 0, camDown = null, lastAngle = null;
let piTime = '', batt = {p: -1, s: 'none', txt: '', t: 0}, batt2 = null, social = null, brainLabel = '';
let toast = null, modal = null, showImg = null, camImg = null, asleep = false, info = null;
let listening = false;
const linkUp = () => lastRx && now() - lastRx < 6000;

// ------------------------------------------------------------------ the link (WebSocket)
let ws = null, replaced = false;
function connect() {
  replaced = false;
  ws = new WebSocket(`ws://${location.host}/ws?b=${BUILD}`);
  ws.binaryType = 'arraybuffer';
  ws.onopen = () => { sbuf = new Uint8Array(0); pend = null; sendHello(); };
  ws.onmessage = e => {
    if (typeof e.data === 'string') { try { onControl(JSON.parse(e.data)); } catch (err) { console.warn(err); } }
    else onStream(new Uint8Array(e.data));
  };
  ws.onclose = () => {
    ws = null; camStop(); micStop();
    if (replaced) showWake('Open in another tab', 'The face moved to another tab or window. Tap here to bring it back.');
    else setTimeout(connect, 1500);
  };
}
function send(o) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); }
function sendMedia(kind, head, body) {
  if (!ws || ws.readyState !== 1) return;
  const b = new Uint8Array(1 + head.length + body.byteLength);
  b[0] = kind; b.set(head, 1); b.set(new Uint8Array(body), 1 + head.length);
  ws.send(b);
}
const evt = t => send({t});

function i2cInfo() { return {sda: -1, scl: -1, found: motionOk ? ['0x68'] : []}; }
function phoneCaps() {
  const md = navigator.mediaDevices;
  return {cam: !!(md && md.getUserMedia), mic: !!(md && md.getUserMedia), motion: motionOk, battery: !!navigator.getBattery,
          audio: !!(actx && actx.state === 'running'), wakelock: 'wakeLock' in navigator, ua: navigator.userAgent,
          screen: [screen.width, screen.height], dpr: window.devicePixelRatio || 1};
}
function sendHello() {
  send({t: 'hello', fw: FW, ver: VER, panel: 'browser', st7789: false, w: W, h: H, cw: DW, ch: DH,
        img_max: 8 << 20, prev_max: 0, heap: 0, reset: 0, shot: 0, gbf: 1, wav: 1, web: 1, png: 1, keys: 1,
        theme: C.name, canvas: true, calibrated: 'browser', page,
        set: {bright: S.bright, autob: S.autob, vol: S.vol, theme: S.theme, rot180: S.rot180, invert: S.invert, st7789: false,
              orient: S.orient, sharp: S.sharp, upauto: S.upauto},
        i2c: i2cInfo(), phone: phoneCaps()});
}
setInterval(() => {
  send({t: 'hb', page, up: Math.round((now() - t0) / 1000), heap: 0, minheap: 0, lux: -1, rx: rxCount, rxerr: rxErr,
        mood: MOODS.indexOf(curMood), asleep});
}, 3000);

// the CYD byte stream: JSON lines; "img" / "pcm" / "gbf" / "wav" headers are followed by "len" bytes of payload
let sbuf = new Uint8Array(0), pend = null;
const dec = new TextDecoder();
const BINARY = new Set(['img', 'pcm', 'gbf', 'wav']);
function onStream(u8) {
  const b = new Uint8Array(sbuf.length + u8.length);
  b.set(sbuf); b.set(u8, sbuf.length); sbuf = b;
  for (;;) {
    if (pend) {
      if (sbuf.length < pend.len) break;
      const payload = sbuf.slice(0, pend.len);
      sbuf = sbuf.slice(pend.len);
      const m = pend; pend = null;
      onPayload(m, payload);
      continue;
    }
    const nl = sbuf.indexOf(10);
    if (nl < 0) { if (sbuf.length > 65536) sbuf = new Uint8Array(0); break; }
    const line = dec.decode(sbuf.subarray(0, nl)).trim();
    sbuf = sbuf.slice(nl + 1);
    if (line[0] !== '{') continue;
    let d;
    try { d = JSON.parse(line); } catch (e) { rxErr++; continue; }
    lastRx = now(); rxCount++;
    if (!helloAcked) helloAcked = true;
    if (BINARY.has(d.t) && d.len > 0) { pend = d; continue; }
    try { onMsg(d); } catch (e) { console.warn('message', d.t, e); }
  }
}
const ack = (id, ok, why) => send(why ? {t: 'ack', id, ok, why} : {t: 'ack', id, ok});

// ------------------------------------------------------------------ messages from the computer
function onMsg(d) {
  switch (d.t) {
    case 'face': faceMsg(d); break;
    case 'toast': toast = {msg: String(d.msg || ''), until: now() + (d.ms || 2500)}; break;
    case 'ask': {
      const o = (d.opts && d.opts.length ? d.opts : ['OK']).slice(0, 3).map(String);
      modal = {id: String(d.id || ''), title: String(d.title || 'Question'), q: String(d.q || ''), opts: o};
      wakeScreen(); chime(1); break;
    }
    case 'qr': {
      const link = String(d.text || '');
      modal = {id: '', title: String(d.title || 'Link'), q: [d.sub, link].filter(Boolean).join('\n'), opts: link.startsWith('http') ? ['OK', 'Open here'] : ['OK'],
               local: true, link, qr: null};
      const m = modal;                         // the QR code itself comes from the page's server (roboos/webscreen.py)
      fetch('/qr?t=' + encodeURIComponent(link)).then(r => r.ok ? r.json() : null).then(j => { if (j && j.rows && j.rows.length) m.qr = j.rows; }).catch(() => {});
      wakeScreen(); break;
    }
    case 'page': goPage(String(d.name || 'face'), true); break;
    case 'beep': if (Number.isInteger(d.chime)) chime(d.chime); else tone(d.hz || 1000, d.ms || 120); break;
    case 'lips': lips = {lv: String(d.lv || ''), ms: Math.min(200, Math.max(10, d.ms || 40)), t0: now()}; break;
    case 'listen_state': listening = !!d.on; break;
    case 'time': piTime = String(d.hm || ''); break;
    case 'batt':
      batt = {p: d.p === undefined ? -1 : d.p, v: d.v || 0, s: d.s || 'none', txt: String(d.txt || ''), t: now()};
      // a second battery next to it: the phone's own, when the motor pack has a sensor (robotd/phone.py screen_msg)
      batt2 = d.p2 === undefined ? null : {p: d.p2, s: d.s2 || 'none', txt: String(d.txt2 || '')};
      break;
    case 'social': social = {likes: d.likes || 0, followers: d.followers || 0, posts: d.posts || 0}; break;
    case 'brain': brainLabel = String(d.label || ''); break;
    case 'cfg': onCfg(d); break;
    case 'imu_stream': imuSet(!!d.on, d.hz || 50); break;
    case 'i2c_scan': send({t: 'i2c', i2c: i2cInfo(), ok: 0, fail: 0}); break;
    case 'hello?': sendHello(); break;
    case 'ping': send({t: 'pong', id: d.id || 0, up: Math.round(now() - t0)}); break;
    case 'restart': location.reload(); break;
    case 'calibrate': toast = {msg: 'A browser screen needs no touch calibration', until: now() + 2500}; break;
    default: break;      // status / devices / tests / logs ...: the CYD's own pages; here RoboOS and the web app show them
  }
}
function onCfg(d) {
  for (const k of ['bright', 'vol', 'theme']) if (Number.isInteger(d[k])) S[k] = d[k];
  const turned = S.rot180;
  if (typeof d.upauto === 'boolean') { S.upauto = d.upauto; upCand = null; }
  for (const k of ['invert', 'rot180', 'autob']) if (typeof d[k] === 'boolean' && !(k === 'rot180' && S.upauto)) S[k] = d[k];
  if (S.rot180 !== turned) layout();                     // the buttons and the game pad move with it
  if (typeof d.sleep === 'boolean') asleep = d.sleep;
  if (typeof d.sharp === 'boolean') { S.sharp = d.sharp; layout(); }
  if (typeof d.orient === 'string') {
    const base = d.orient.endsWith(FLIP_WORD) ? d.orient.slice(0, -FLIP_WORD.length) : d.orient;
    if (ORIENTS.includes(base) && (base !== S.orient || d.orient.endsWith(FLIP_WORD))) setOrient(d.orient);
  }
  S.theme = Math.min(THEMES.length - 1, Math.max(0, S.theme));
  applyTheme(S.theme); applyDisplay(); saveSettings();
  if (speechGain) speechGain.gain.value = VOLS[S.vol] ?? 0.7;
}

// binary payloads
let drawChain = Promise.resolve();
function onPayload(m, data) {
  if (m.t === 'pcm') return playPcm(m, data);
  if (m.t === 'wav') return playWav(m, data);
  if (m.t === 'gbf') return ack(m.id, gbFrame(m, data), page === 'desktop' ? undefined : 'not_shown');
  drawChain = drawChain.then(async () => {
    let bmp;
    try { bmp = await createImageBitmap(new Blob([data], {type: data[0] === 0x89 ? 'image/png' : 'image/jpeg'})); }
    catch (e) { rxErr++; return ack(m.id, false, 'decode'); }
    const slot = m.slot || '';
    const x = m.x ?? 0, y = m.y ?? BAR, w = m.w ?? DW, h = m.h ?? DH;
    if (slot === 'desk') {
      dctx.drawImage(bmp, x, y);
      deskHasFrame = true;
      return ack(m.id, true, page === 'desktop' ? undefined : 'not_shown');
    }
    if (slot === 'cam') {
      camImg = {bmp, x, y, w, h};
      return ack(m.id, true, page === 'camera' ? undefined : 'not_shown');
    }
    if (slot === 'show') {
      if (modal) return ack(m.id, true, 'not_shown');
      showImg = {bmp, x, y, w, h, caption: String(m.caption || '')};
      return ack(m.id, true);
    }
    ack(m.id, true, 'not_shown');      // photos page previews: not on a browser screen (the web app has the photos)
  });
}

// Game Boy rows: [row][n][n bytes], n == 40 = 2-bit pixels (4 a byte, leftmost in the top bits), else (count, byte) pairs
const gbImg = new ImageData(160, 1);
function gbFrame(m, data) {
  if (page !== 'desktop' || modal || showImg || !deskHasFrame) return false;
  const x = m.x ?? 80, y = m.y ?? 56;
  const pal = (m.pal || [0xFFFF, 0xAD55, 0x52AA, 0x0000]).map(c => [((c >> 11) & 31) * 255 / 31, ((c >> 5) & 63) * 255 / 63, (c & 31) * 255 / 31]);
  const packed = new Uint8Array(40);
  let i = 0;
  while (i + 2 <= data.length) {
    const row = data[i], n = data[i + 1];
    i += 2;
    if (row >= 144 || n > 40 || i + n > data.length) break;
    if (n === 40) packed.set(data.subarray(i, i + 40));
    else {
      let o = 0;
      for (let k = 0; k + 1 < n; k += 2) for (let c = data[i + k]; c > 0 && o < 40; c--) packed[o++] = data[i + k + 1];
      while (o < 40) packed[o++] = 0;
    }
    i += n;
    const px = gbImg.data;
    for (let b = 0; b < 40; b++) {
      const v = packed[b];
      for (let q = 0; q < 4; q++) {
        const c = pal[(v >> (6 - 2 * q)) & 3], p = (b * 4 + q) * 4;
        px[p] = c[0]; px[p + 1] = c[1]; px[p + 2] = c[2]; px[p + 3] = 255;
      }
    }
    dctx.putImageData(gbImg, x, y + row);
  }
  return true;
}

// ------------------------------------------------------------------ sound
const VOLS = [0, 0.35, 0.7, 1.0];
let actx = null, speechGain = null, analyser = null, pcmNext = 0, playingUntil = 0, lips = null;
function audioInit() {
  if (actx) return actx.resume();
  const AC = window.AudioContext || window.webkitAudioContext;
  if (!AC) return Promise.resolve();
  actx = new AC();
  speechGain = actx.createGain();
  speechGain.gain.value = VOLS[S.vol] ?? 0.7;
  analyser = actx.createAnalyser();
  analyser.fftSize = 512;
  speechGain.connect(analyser);
  analyser.connect(actx.destination);
  return actx.resume();
}
const audioOk = () => actx && actx.state === 'running';
function tone(hz, ms, at) {
  if (!audioOk()) return 0;
  const t = Math.max(actx.currentTime, at || 0), o = actx.createOscillator(), g = actx.createGain();
  o.type = 'square'; o.frequency.value = hz;
  g.gain.setValueAtTime(0.08 * (VOLS[S.vol] ?? 0.7), t);
  g.gain.setValueAtTime(0, t + ms / 1000);
  o.connect(g); g.connect(actx.destination);
  o.start(t); o.stop(t + ms / 1000 + 0.02);
  return t + ms / 1000;
}
function chime(kind) {
  const seq = {0: [[880, 70], [1175, 70], [1568, 110]], 1: [[1319, 90], [988, 120]], 2: [[392, 160], [330, 220]]}[kind] || [[1000, 100]];
  let t = 0;
  for (const [hz, ms] of seq) t = tone(hz, ms, t);
}
function playPcm(m, data) {           // unsigned 8-bit mono (the CYD earpiece format), paced by acks like the firmware
  if (!audioOk()) return ack(m.id, false, 'audio_locked');
  const rate = m.rate || 8000, buf = actx.createBuffer(1, data.length, rate), ch = buf.getChannelData(0);
  for (let i = 0; i < data.length; i++) ch[i] = (data[i] - 128) / 128;
  const src = actx.createBufferSource();
  src.buffer = buf; src.connect(speechGain);
  pcmNext = Math.max(pcmNext, actx.currentTime + 0.05);
  src.start(pcmNext);
  pcmNext += buf.duration;
  playingUntil = Math.max(playingUntil, now() + (pcmNext - actx.currentTime) * 1000);
  const ahead = pcmNext - actx.currentTime;
  setTimeout(() => ack(m.id, true), Math.max(0, (ahead - 0.6) * 1000));
}
function playWav(m, data) {            // a whole WAV (better than the earpiece's 8 kHz): acked when it has played
  if (!audioOk()) return ack(m.id, false, 'audio_locked');
  actx.decodeAudioData(data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength)).then(buf => {
    const src = actx.createBufferSource();
    src.buffer = buf; src.connect(speechGain);
    const at = Math.max(pcmNext, actx.currentTime + 0.02);
    src.start(at);
    pcmNext = at + buf.duration;
    playingUntil = now() + (pcmNext - actx.currentTime) * 1000;
    src.onended = () => ack(m.id, true);
  }).catch(() => ack(m.id, false, 'decode'));
}
const lvBuf = new Uint8Array(512);
function audioLevel() {               // 0..62 like the firmware's audioLevel()
  let l = 0;
  if (lips) {
    const i = Math.floor((now() - lips.t0) / lips.ms);
    if (i < lips.lv.length) l = Math.min(62, Math.max(0, (lips.lv.charCodeAt(i) - 48) * 2));
    else lips = null;
  }
  if (analyser && now() < playingUntil + 150) {
    analyser.getByteTimeDomainData(lvBuf);
    let s = 0;
    for (let i = 0; i < lvBuf.length; i++) { const v = lvBuf[i] - 128; s += v * v; }
    l = Math.max(l, Math.min(62, Math.sqrt(s / lvBuf.length) * 1.6));
  }
  return l;
}
const audioPlaying = () => now() < playingUntil || !!lips;

// ------------------------------------------------------------------ face (a port of firmware face.ino)
let curMood = 'idle', baseMood = 'idle', moodUntil = 0;
let lookX = 0, lookY = 0, tgtX = 0, tgtY = 0, nextSacc = 1200, nextBlink = 2500, blinkStart = 0, lookHoldUntil = 0;
let blinking = false, doubleBlink = false, sayText = '', sayUntil = 0, sayStart = 0;
const rnd = (a, b) => a + Math.floor(Math.random() * (b - a));
function moodColor(m) {
  const e = C.eyes;
  return {happy: e[1], sad: e[2], warning: e[3], thinking: e[4], love: e[5], sleepy: e[6]}[m] || e[0];
}
function setMood(m, hold) {
  if (!MOODS.includes(m)) m = 'idle';
  if (hold) { curMood = m; moodUntil = now() + hold; }
  else { baseMood = m; if (!moodUntil) curMood = m; }
}
function faceMsg(d) {
  if (typeof d.mood === 'string') {
    const m = MOODS.includes(d.mood) ? d.mood : 'idle';
    if (d.hold) setMood(m, d.hold); else { moodUntil = 0; setMood(m, 0); curMood = m; }
  }
  if (Array.isArray(d.look)) {
    tgtX = Math.max(-1, Math.min(1, +d.look[0] || 0));
    tgtY = Math.max(-1, Math.min(1, +d.look[1] || 0));
    lookHoldUntil = now() + (d.look_ms || 2500);
  }
  if (typeof d.say === 'string') {
    sayText = d.say; sayStart = now();
    sayUntil = now() + (d.sec || (2 + Math.floor(sayText.length / 8))) * 1000;
  }
  if (d.blink) { blinking = true; blinkStart = now(); }
  if (Number.isInteger(d.chime)) chime(d.chime);
}
function toggleListen() {            // push-to-talk
  listening = !listening;
  evt(listening ? 'listen' : 'listen_stop');
  tone(listening ? 1400 : 900, 40);
}
function faceTap(x, y) {             // content coordinates; the robot gets face coordinates (0..320, 0..220)
  if (inR(L.menu, x, y)) return goPage('menu');
  if (inR(L.talk, x, y)) return toggleListen();
  const fx = (x - L.face.x) / L.face.s, fy = (y - L.face.y) / L.face.s;
  send({t: 'touch', page: 'face', x: Math.round(fx), y: Math.round(fy)});
  setMood('happy', 1600);
  tgtX = Math.max(-1, Math.min(1, (fx - 160) / 160)); tgtY = Math.max(-1, Math.min(1, (fy - 100) / 110));
  lookHoldUntil = now() + 1200;
}

// drawing helpers in the firmware's terms (LovyanGFX)
function fill(c) { ctx.fillStyle = c; }
function rect(x, y, w, h, c) { fill(c); ctx.fillRect(x, y, w, h); }
function rrect(x, y, w, h, r, c) { fill(c); ctx.beginPath(); ctx.roundRect(x, y, w, h, Math.max(0, Math.min(r, w / 2, h / 2))); ctx.fill(); }
function circle(x, y, r, c) { fill(c); ctx.beginPath(); ctx.arc(x, y, Math.max(0, r), 0, Math.PI * 2); ctx.fill(); }
function ellipse(x, y, rx, ry, c) { fill(c); ctx.beginPath(); ctx.ellipse(x, y, Math.max(0, rx), Math.max(0, ry), 0, 0, Math.PI * 2); ctx.fill(); }
function tri(x0, y0, x1, y1, x2, y2, c) { fill(c); ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.lineTo(x2, y2); ctx.closePath(); ctx.fill(); }
function arcBand(x, y, r0, r1, a0, a1, c) {     // fillArc: degrees, 0 = right, clockwise
  const A = Math.PI / 180;
  fill(c); ctx.beginPath(); ctx.arc(x, y, r1, a0 * A, a1 * A, false);
  if (r0 > 0) ctx.arc(x, y, r0, a1 * A, a0 * A, true); else ctx.lineTo(x, y);
  ctx.closePath(); ctx.fill();
}
function wline(x0, y0, x1, y1, r, c) { ctx.strokeStyle = c; ctx.lineWidth = r * 2; ctx.lineCap = 'round'; ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke(); }
function text(s, x, y, size, c, align = 'center', weight = 'bold') {
  ctx.font = `${weight} ${size}px system-ui, Roboto, "Segoe UI", sans-serif`;
  ctx.fillStyle = c; ctx.textAlign = align; ctx.textBaseline = 'middle';
  ctx.fillText(s, x, y);
}
const FBG = '#000000', MOUTH_IN = '#00303A';

function eye(cx, cy, w, h, open, col, m, left) {
  let eh = h * open; if (eh < 4) eh = 4;
  let r = Math.min(w, eh) / 3;
  if (m === 'surprised') r = Math.min(w, eh) / 2;
  const x0 = cx - w / 2, y0 = cy - eh / 2;
  if (m === 'love') {
    const s = w / 4;
    circle(cx - s, cy - s / 2, s + 2, col); circle(cx + s, cy - s / 2, s + 2, col);
    tri(cx - 2 * s - 2, cy - s / 4, cx + 2 * s + 2, cy - s / 4, cx, cy + 2 * s + 4, col);
    return;
  }
  rrect(x0, y0, w, eh, r, col);
  const inner = left ? x0 + w : x0, outer = left ? x0 : x0 + w;
  if (m === 'happy') ellipse(cx, cy + eh * 0.62, w * 0.72, eh * 0.62, FBG);
  else if (m === 'sleepy') { rect(x0 - 2, y0 - 2, w + 4, eh * 0.55 + 2, FBG); rect(x0, y0 + eh * 0.55 - 3, w, 4, col); }
  else if (m === 'sad' || m === 'warning') tri(outer, y0 - 2, inner, y0 - 2, outer, y0 + eh * 0.5, FBG);
  else if (m === 'thinking' && !left) rect(x0 - 2, y0 + eh * 0.62, w + 4, eh, FBG);
  if (eh > 26 && m !== 'sleepy' && m !== 'happy') circle(cx - w / 5, y0 + eh / 4, Math.max(3, w / 12), '#FFFFFF');
}
function mouth(cx, cy, col, m, t) {
  if (audioPlaying()) {
    const h = 4 + Math.min(26, audioLevel() / 2);
    ellipse(cx, cy + 2, 22, h / 2 + 2, col);
    ellipse(cx, cy + 2, 16, Math.max(1, h / 2 - 2), MOUTH_IN);
    return;
  }
  switch (m) {
    case 'happy': case 'love': arcBand(cx, cy - 8, 0, 24, 0, 180, col); arcBand(cx, cy - 8, 0, 9, 0, 180, MOUTH_IN); break;
    case 'sad': arcBand(cx, cy + 22, 26, 31, 215, 325, col); break;
    case 'surprised': ellipse(cx, cy + 2, 13, 17, col); ellipse(cx, cy + 2, 7, 11, FBG); break;
    case 'curious': circle(cx + 14, cy + 2, 8, col); circle(cx + 14, cy + 2, 4, FBG); break;
    case 'thinking': rrect(cx, cy, 34, 5, 2, col); break;
    case 'warning':
      for (let i = 0; i < 4; i++) wline(cx - 30 + i * 15, cy + (i % 2 ? 6 : -2), cx - 15 + i * 15, cy + (i % 2 ? -2 : 6), 2.2, col);
      break;
    case 'sleepy': { const r = 5 + 2 * Math.sin(t / 600); circle(cx, cy + 4, r, col); circle(cx, cy + 4, r - 3, FBG); break; }
    case 'booting': break;
    default: arcBand(cx, cy - 26, 30, 35, 50, 130, col);
  }
}
function extras(m, t, col) {
  if (m === 'thinking') {
    for (let i = 0; i < 3; i++) circle(250 + i * 16, 28, 5, (Math.floor(t / 300) % 4) > i ? col : C.panel2);
  } else if (m === 'sleepy') {
    const ph = (t % 3000) / 3000;
    text('z', 250 + ph * 20, 50 - ph * 30, 18, col);
    text('z', 236 + ph * 14, 62 - ph * 22, 13, col);
  } else if (m === 'warning') {
    tri(160, 4, 146, 28, 174, 28, C.warn);
    text('!', 160, 20, 13, FBG);
  } else if (m === 'curious') {
    text('?', 262, 30 + 3 * Math.sin(t / 300), 18, col);
  }
}
function drawFace() {
  const t = now();
  if (moodUntil && t > moodUntil) { moodUntil = 0; curMood = baseMood; }
  let m = curMood;
  const noLink = !linkUp() && t - t0 > 6000;
  if (noLink && m !== 'warning') m = 'sleepy';
  if (t > nextSacc && t > lookHoldUntil) {
    tgtX = (rnd(-100, 101) / 100) * 0.8;
    tgtY = (rnd(-100, 101) / 100) * 0.5;
    if (rnd(0, 3) === 0) { tgtX = 0; tgtY = 0; }
    if (m === 'thinking') { tgtX = 0.6; tgtY = -0.7; }
    nextSacc = t + rnd(1200, 4500);
  }
  lookX += (tgtX - lookX) * 0.35;
  lookY += (tgtY - lookY) * 0.35;
  let open = 1;
  if (!blinking && t > nextBlink) { blinking = true; blinkStart = t; doubleBlink = rnd(0, 5) === 0; nextBlink = t + rnd(2200, 6000); }
  if (blinking) {
    const dt = t - blinkStart, B = 170;
    if (dt < B) open = Math.abs(1 - 2 * dt / B);
    else if (doubleBlink && dt < 2 * B + 60) open = dt < B + 60 ? 1 : Math.abs(1 - 2 * (dt - B - 60) / B);
    else blinking = false;
  }
  if (m === 'sleepy') open *= 0.9;
  if (m === 'booting') open = 0.08 + 0.92 * Math.min(1, (t % 2500) / 2500);
  const col = moodColor(m);
  rect(0, 0, CW, CH, FBG);
  ctx.save(); ctx.translate(L.face.x, L.face.y); ctx.scale(L.face.s, L.face.s);
  const bob = 2 * Math.sin(t / 900);
  const dx = lookX * 26, dy = lookY * 14 + bob;
  const ew = 68, eh = 92, sep = 52;
  let ewL = ew, ehL = eh, ewR = ew, ehR = eh;
  if (m === 'curious') { ehL = eh * 1.12; ehR = eh * 0.78; }
  if (m === 'surprised') { ewL = ewR = ew * 0.86; ehL = ehR = eh * 1.08; }
  eye(160 - sep - ew / 2 + 24 + dx, 88 + dy, ewL, ehL, open, col, m, true);
  eye(160 + sep + ew / 2 - 24 + dx, 88 + dy, ewR, ehR, open, col, m, false);
  mouth(160 + dx / 2, 170 + dy / 2, col, m, t);
  extras(m, t, col);
  ctx.restore();
  drawSay(noLink, t);
  faceButton(L.talk, listening ? 'LISTEN' : 'TALK', 'mic', listening);
  faceButton(L.menu, 'MENU', 'grid', false);
}
function drawSay(noLink, t) {
  const b = L.say;
  if (sayUntil && t < sayUntil && sayText) {
    if (b.h > 40) {                         // portrait: the whole sentence, wrapped, scrolling up when long
      const size = 15, lh = 20, lines = wrap(sayText, b.w - 24, size), maxL = Math.max(1, Math.floor((b.h - 12) / lh));
      const step = Math.max(0, Math.floor((t - sayStart - 1800) / 2200));
      const first = lines.length > maxL ? Math.min(lines.length - maxL, step) : 0, shown = lines.slice(first, first + maxL);
      rrect(b.x, b.y, b.w, b.h, 12, C.panel);
      const y0 = b.y + (b.h - shown.length * lh) / 2 + lh / 2;
      shown.forEach((l, i) => text(l, b.x + b.w / 2, y0 + i * lh, size, C.text, 'center', 'normal'));
      return;
    }
    rect(b.x, b.y, b.w, b.h, C.panel);
    ctx.font = 'bold 12px system-ui, Roboto, sans-serif';
    const tw = ctx.measureText(sayText).width, span = b.w;
    ctx.save(); ctx.beginPath(); ctx.rect(b.x, b.y, span, b.h); ctx.clip();
    if (tw <= span - 8) text(sayText, b.x + span / 2, b.y + 13, 12, C.text);
    else {
      const off = Math.floor((t - sayStart) / 18) % (tw + 60);
      text(sayText, b.x + 4 - (t - sayStart < 800 ? 0 : off), b.y + 13, 12, C.text, 'left');
    }
    ctx.restore();
  } else if (noLink) {
    text('waiting for the robot...', b.x + b.w / 2, b.y + b.h / 2, b.h > 40 ? 14 : 11, C.dim, 'center', 'normal');
  }
}
function faceButton(b, label, ic, hot) {
  const big = b.h > 34;
  rrect(b.x, b.y, b.w, b.h, Math.min(16, b.h / 2, b.w / 2), hot ? '#C02828' : C.panel2);
  const col = hot ? '#FFFFFF' : C.accent, cx = b.x + b.w / 2, cy = b.y + b.h / 2;
  if (!big) return text(label, cx, cy, 11, col);
  if (b.h > b.w) { icon(ic, cx, cy - 14, col); text(label, cx, cy + 22, 13, col); }   // a tall button: icon over label
  else { icon(ic, cx - 34, cy, col); text(label, cx + 16, cy, 15, col); }
}

// ------------------------------------------------------------------ pages
const TITLES = {menu: 'Menu', desktop: 'RoboOS', camera: 'Camera', show: 'Picture'};
// the menu: 5 columns x 3 rows like the firmware's; app = a RoboOS app to open
const TILES = [
  {label: 'Face', page: 'face', icon: 'face'}, {label: 'RoboOS', page: 'desktop', icon: 'win'},
  {label: 'Games', page: 'desktop', app: 'games', icon: 'game'}, {label: 'Camera', page: 'camera', icon: 'cam'},
  {label: 'Settings', page: 'desktop', app: 'settings', icon: 'gear'},
  {label: 'Files', page: 'desktop', app: 'files', icon: 'files'}, {label: 'Logs', page: 'desktop', app: 'logs', icon: 'logs'},
  {label: 'Talk', act: 'talk', icon: 'mic'}, {label: 'Web app', act: 'web', icon: 'globe'},
  {label: 'About', page: 'desktop', app: 'about', icon: 'info'},
  {label: 'Sleep', act: 'sleep', icon: 'moon'}, {label: 'Full screen', act: 'full', icon: 'full'},
  {label: 'Reload', act: 'reload', icon: 'reload'}, {label: 'Rotate', act: 'rotate', icon: 'rot'},
  {label: 'Pair', act: 'pair', icon: 'qr'},    // the CYD has PAIR A PHONE on its About page; RoboOS's About app does not
];
function goPage(p, fromPi) {
  if (!['face', 'menu', 'desktop', 'camera'].includes(p)) p = 'face';   // CYD-only pages: the face (RoboOS has those apps)
  if (p === 'desktop' && page !== 'desktop') deskHasFrame = false;
  if (p !== page) { page = p; send({t: 'page', name: p}); }
  else if (!fromPi) send({t: 'page', name: p});
}
function goBack() { goPage(page === 'menu' ? 'face' : page === 'face' ? 'face' : 'menu'); }
function menuTap(x, y) {
  const g = L.grid, lx = (x - g.x) / g.ts, ly = (y - g.y) / g.ts;
  const col = Math.floor(lx / 63), row = Math.floor(ly / 72);
  if (lx < 0 || ly < 0 || col >= g.cols || row >= g.rows) return;
  const tile = TILES[row * g.cols + col];
  if (!tile) return;
  if (tile.app) send({t: 'open_app', name: tile.app});
  if (tile.act === 'talk') { goPage('face'); toggleListen(); return; }
  if (tile.act === 'rotate') {
    const i = ORIENT_STEPS.findIndex(([o, f]) => o === S.orient && f === (S.upauto ? 'auto' : S.rot180));
    const [o, f] = ORIENT_STEPS[(i + 1) % ORIENT_STEPS.length];
    setOrient(o, f); return;
  }
  if (tile.act === 'web') { window.open(`http://${location.hostname}:8080/`, '_blank'); return; }
  if (tile.act === 'sleep') { asleep = true; evt('sleep'); goPage('face'); return; }
  if (tile.act === 'full') { fullscreen(true); return; }
  if (tile.act === 'reload') { location.reload(); return; }
  if (tile.act === 'pair') { evt('pair_request'); return; }          // robotd answers with a QR code to sign in a phone
  goPage(tile.page);
}
function icon(k, cx, cy, col) {
  ctx.save();
  switch (k) {
    case 'face': rrect(cx - 14, cy - 8, 10, 14, 3, col); rrect(cx + 4, cy - 8, 10, 14, 3, col); arcBand(cx, cy + 2, 10, 13, 40, 140, col); break;
    case 'win': rrect(cx - 15, cy - 11, 30, 22, 3, col); rect(cx - 13, cy - 6, 26, 15, C.panel); rect(cx - 13, cy + 5, 26, 4, col); break;
    case 'game': rrect(cx - 15, cy - 8, 30, 16, 7, col); rect(cx - 10, cy - 1, 8, 3, C.panel); rect(cx - 7, cy - 4, 3, 9, C.panel);
      circle(cx + 7, cy - 2, 2, C.panel); circle(cx + 10, cy + 2, 2, C.panel); break;
    case 'cam': rrect(cx - 15, cy - 8, 30, 20, 4, col); rect(cx - 6, cy - 12, 12, 5, col); circle(cx, cy + 2, 6, C.panel); circle(cx, cy + 2, 3, col); break;
    case 'gear': circle(cx, cy, 12, col); circle(cx, cy, 5, C.panel);
      for (let a = 0; a < 8; a++) { const r = a * Math.PI / 4; circle(cx + Math.cos(r) * 13, cy + Math.sin(r) * 13, 3, col); } break;
    case 'files': rrect(cx - 15, cy - 10, 30, 22, 3, col); rect(cx - 15, cy - 13, 13, 5, col); break;
    case 'logs': for (let i = 0; i < 4; i++) rect(cx - 13, cy - 10 + i * 6, i % 2 ? 18 : 26, 3, col); break;
    case 'mic': rrect(cx - 5, cy - 13, 10, 18, 5, col); arcBand(cx, cy, 9, 11, 0, 180, col); rect(cx - 1, cy + 10, 2, 5, col); break;
    case 'globe': circle(cx, cy, 13, col); ellipse(cx, cy, 5, 12, C.panel); rect(cx - 13, cy - 1, 26, 2, C.panel); break;
    case 'info': circle(cx, cy, 13, col); text('i', cx, cy + 1, 16, C.panel, 'center', 'bold'); break;
    case 'moon': circle(cx, cy, 12, col); circle(cx + 6, cy - 4, 10, C.panel); break;
    case 'full': for (const [sx, sy] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) { rect(cx + sx * 13 - (sx > 0 ? 9 : 0), cy + sy * 11 - (sy > 0 ? 2 : 0), 9, 2, col); rect(cx + sx * 13 - (sx > 0 ? 2 : 0), cy + sy * 11 - (sy > 0 ? 9 : 0), 2, 9, col); } break;
    case 'rot': rrect(cx - 7, cy - 12, 14, 24, 3, col); rect(cx - 5, cy - 9, 10, 16, C.panel);
      ctx.strokeStyle = col; ctx.lineWidth = 2.5; ctx.beginPath(); ctx.arc(cx, cy, 15, -0.9, 0.4); ctx.stroke();
      tri(cx + 15, cy + 9, cx + 9, cy + 2, cx + 18, cy + 1, col); break;
    case 'qr': for (const [qx, qy] of [[-13, -13], [3, -13], [-13, 3]]) { rect(cx + qx, cy + qy, 10, 10, col); rect(cx + qx + 2.5, cy + qy + 2.5, 5, 5, C.panel); rect(cx + qx + 4, cy + qy + 4, 2, 2, col); }
      rect(cx + 4, cy + 4, 4, 4, col); rect(cx + 9, cy + 9, 4, 4, col); rect(cx + 9, cy + 3, 3, 3, col); break;
    case 'grid': for (let i = 0; i < 9; i++) rrect(cx - 11 + (i % 3) * 8, cy - 11 + Math.floor(i / 3) * 8, 6, 6, 1.5, col); break;
    case 'reload': ctx.strokeStyle = col; ctx.lineWidth = 3; ctx.beginPath(); ctx.arc(cx, cy, 10, 0.3, Math.PI * 1.8); ctx.stroke(); tri(cx + 10, cy - 10, cx + 13, cy - 1, cx + 4, cy - 3, col); break;
    default: circle(cx, cy, 10, col);
  }
  ctx.restore();
}
function drawMenu() {
  rect(0, 0, CW, CH, C.bg);
  const g = L.grid;
  ctx.save(); ctx.translate(g.x, g.y); ctx.scale(g.ts, g.ts);
  for (let i = 0; i < TILES.length; i++) {
    const x = (i % g.cols) * 63 + 1.5, y = Math.floor(i / g.cols) * 72 + 3;
    rrect(x, y, 60, 66, 8, C.panel);
    icon(TILES[i].icon, x + 30, y + 26, i === 0 ? moodColor(curMood) : C.accent);
    const lab = TILES[i].act === 'rotate' ? ({auto: 'Rotate: auto', landscape: 'Landscape', portrait: 'Portrait'}[S.orient] +
                                             (S.upauto ? '' : S.rot180 ? ' flip' : ' fixed')) : TILES[i].label;
    text(lab, x + 30, y + 54, 10, C.text, 'center', '600');
  }
  ctx.restore();
}
function drawDesktop() {
  if (!deskHasFrame) {
    rect(0, 0, CW, CH, '#008080');
    text(linkUp() ? 'starting RoboOS...' : 'no link to the robot', CW / 2, CH / 2, 12, '#FFFFFF', 'center', 'normal');
    return;
  }
  // on whole screen pixels: x and y rounded in screen pixels, k screen pixels per RoboOS pixel
  const d = L.desk, x = Math.round(d.x * scale) / scale, y = Math.round((BAR + d.y) * scale) / scale - BAR;
  ctx.imageSmoothingEnabled = !S.sharp;
  ctx.drawImage(desk, 0, BAR, DW, DH, x, y, d.w, d.h);
  drawPad();
}
const padDown = new Map();                  // pointer id -> pad key held
function drawPad() {
  const held = new Set(padDown.values());
  for (const b of L.pad) {
    const on = held.has(b.k), bg = on ? C.accent : C.panel2, fg = on ? C.panel : C.text;
    if (b.pill) { rrect(b.x - b.r * 1.5, b.y - b.r * 0.55, b.r * 3, b.r * 1.1, b.r * 0.55, bg); text(b.label, b.x, b.y, Math.max(8, b.r * 0.42), fg, 'center', '600'); }
    else if (b.round) { circle(b.x, b.y, b.r, on ? C.accent : C.btn); text(b.label, b.x, b.y, b.r * 0.8, '#FFFFFF'); }
    else { rrect(b.x - b.r, b.y - b.r, b.r * 2, b.r * 2, b.r * 0.35, bg); text(b.label, b.x, b.y, b.r * 0.75, fg); }
  }
}
function boxed(fn) {                        // draw a 320 x 220 page as big as fits, centred
  ctx.save(); ctx.translate(L.box.x, L.box.y); ctx.scale(L.box.s, L.box.s); fn(); ctx.restore();
}
function drawCamera() {
  rect(0, 0, CW, CH, C.bg);
  if (camImg) { ctx.imageSmoothingEnabled = true; boxed(() => ctx.drawImage(camImg.bmp, camImg.x, camImg.y - BAR, camImg.w, camImg.h)); }
  else text(camOn ? 'camera starting...' : 'waiting for the camera...', CW / 2, CH / 2, 12, C.dim, 'center', 'normal');
}
function drawBar() {
  rect(0, 0, LW, BAR, C.panel);
  const clock = piTime || new Date().toTimeString().slice(0, 5);
  if (page === 'face') {
    text(clock, 6, 10, 12, C.text, 'left');
    const two = batt2 && batt.s !== 'none' && now() - batt.t < 60000;     // two batteries need the right half of the bar
    if (social) text(`♥ ${social.likes}   ☺ ${social.followers}`, two ? 44 : LW / 2, 10, 11, C.dim, two ? 'left' : 'center', '600');
  } else {
    text('< ' + (TITLES[page] || page), 6, 10, 12, C.accent, 'left');
    text(clock, LW / 2, 10, 12, C.text);
  }
  circle(LW - 7, 10, 3, linkUp() ? C.ok : C.bad);           // link dot
  if (batt.s !== 'none' && now() - batt.t < 60000) {
    if (!batt2) battIcon(LW - 40, batt, null);                // one battery (the phone's, or a robot's pack): as always
    else {
      battIcon(LW - 40, batt, 'wheel');                       // the motor pack: a wheel in front of it
      battIcon(LW - 40 - 66, batt2, 'phone');                 // the phone's own: a phone in front of it
    }
  }
}
function battIcon(x, b, sym) {                                 // level text, then the bar (x = left edge of the bar); sym = what it powers
  const y = 5, pct = Math.max(0, Math.min(100, b.p));
  const c = b.s === 'crit' ? C.bad : b.s === 'low' ? C.warn : b.s === 'chg' || b.s === 'ext' ? C.blue : C.ok;
  ctx.strokeStyle = C.text; ctx.lineWidth = 1; ctx.strokeRect(x + 0.5, y + 0.5, 22, 10); rect(x + 23, y + 3, 2, 5, C.text);
  rect(x + 2, y + 2, 19 * pct / 100, 7, c);
  ctx.font = '600 10px system-ui, Roboto, sans-serif';
  const tw = b.txt ? ctx.measureText(b.txt).width : 0;
  if (b.txt) text(b.txt, x - 3, 10, 10, C.text, 'right', '600');
  const sx = x - 3 - tw - 9;                                   // the symbol's centre, left of the text
  ctx.strokeStyle = C.dim; ctx.lineWidth = 1.2;
  if (sym === 'wheel') {                                       // a wheel: rim, hub, three spokes
    ctx.beginPath(); ctx.arc(sx, 10, 5, 0, 2 * Math.PI); ctx.stroke();
    for (let k = 0; k < 3; k++) { const r = k * 2 * Math.PI / 3 - Math.PI / 2; ctx.beginPath(); ctx.moveTo(sx, 10); ctx.lineTo(sx + 5 * Math.cos(r), 10 + 5 * Math.sin(r)); ctx.stroke(); }
    circle(sx, 10, 1.5, C.dim);
  } else if (sym === 'phone') {                                // a phone: tall rounded outline, a dot for the button
    ctx.beginPath(); ctx.roundRect ? ctx.roundRect(sx - 3.5, 3.5, 7, 12, 1.5) : ctx.rect(sx - 3.5, 3.5, 7, 12); ctx.stroke();
    circle(sx, 13.3, 0.9, C.dim);
  }
}
function drawToast() {
  if (!toast) return;
  if (now() > toast.until) { toast = null; return; }
  ctx.font = '600 11px system-ui, Roboto, sans-serif';
  const w = Math.min(300, ctx.measureText(toast.msg).width + 24);
  rrect((CW - w) / 2, CH - 40, w, 26, 10, C.panel2);
  ctx.save(); ctx.beginPath(); ctx.rect((CW - w) / 2 + 6, CH - 40, w - 12, 26); ctx.clip();
  text(toast.msg, CW / 2, CH - 27, 11, C.text, 'center', '600');
  ctx.restore();
}
function wrap(s, maxW, size) {
  ctx.font = `normal ${size}px system-ui, Roboto, sans-serif`;
  const out = [];
  for (const para of String(s).split('\n')) {
    let line = '';
    for (const word of para.split(' ')) {
      const t = line ? line + ' ' + word : word;
      if (ctx.measureText(t).width > maxW && line) { out.push(line); line = word; } else line = t;
    }
    out.push(line);
  }
  return out;
}
function askXY(x, y) { return [(x - L.ask.x) / L.ask.s, (y - L.ask.y) / L.ask.s]; }   // content -> question box
function modalButtons() {
  const n = modal.opts.length, gap = 8, x0 = modal.qr ? 154 : 24, w = modal.qr ? 142 : 272, bw = (w - gap * (n - 1)) / n;
  return modal.opts.map((o, i) => ({x: x0 + i * (bw + gap), y: 168, w: bw, h: 34, label: o}));
}
function drawModal() {
  rect(0, 0, CW, CH, 'rgba(0,0,0,0.6)');
  ctx.save(); ctx.translate(L.ask.x, L.ask.y); ctx.scale(L.ask.s, L.ask.s);
  rrect(12, 10, 296, 200, 12, C.panel);
  text(modal.title, 160, 30, 14, C.accent);
  if (modal.qr) {                              // QR on the left (white, with its quiet zone), the text beside it
    const n = modal.qr.length, size = 118, px = size / (n + 8), qx = 24, qy = 42;
    rect(qx, qy, size, size, '#FFFFFF');
    modal.qr.forEach((row, r) => { for (let c = 0; c < n; c++) if (row[c] === '1') rect(qx + (c + 4) * px, qy + (r + 4) * px, px + 0.05, px + 0.05, '#000000'); });
    wrap(modal.q, 140, 11).slice(0, 7).forEach((l, i) => text(l, 154, 50 + i * 15, 11, C.text, 'left', 'normal'));
  } else
    wrap(modal.q, 272, 12).slice(0, 7).forEach((l, i) => text(l, 24, 52 + i * 16, 12, C.text, 'left', 'normal'));
  modalButtons().forEach((b, i) => { rrect(b.x, b.y, b.w, b.h, 8, i === 0 ? C.btn : C.panel2); text(b.label, b.x + b.w / 2, b.y + b.h / 2, 12, '#FFFFFF', 'center', '600'); });
  ctx.restore();
}
function drawShow() {
  rect(0, 0, CW, CH, C.bg);
  ctx.imageSmoothingEnabled = true;
  boxed(() => ctx.drawImage(showImg.bmp, showImg.x, showImg.y - BAR, showImg.w, showImg.h));
  if (showImg.caption) { rect(0, CH - 20, CW, 20, 'rgba(0,0,0,0.55)'); text(showImg.caption, CW / 2, CH - 10, 11, '#FFFFFF', 'center', '600'); }
}

function render() {
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.fillStyle = '#000'; ctx.fillRect(0, 0, cv.width, cv.height);
  if (asleep) return;
  if (S.rot180) ctx.setTransform(-scale, 0, 0, -scale, cv.width, cv.height);
  else ctx.setTransform(scale, 0, 0, scale, 0, 0);
  ctx.save(); ctx.beginPath(); ctx.rect(0, 0, LW, LH); ctx.clip();
  drawBar();
  ctx.translate(0, BAR);
  if (showImg) drawShow();
  else if (page === 'menu') drawMenu();
  else if (page === 'desktop') drawDesktop();
  else if (page === 'camera') drawCamera();
  else drawFace();
  drawToast();
  if (modal) drawModal();
  ctx.restore();
}
let lastFrame = 0;
function loop(ts) {
  if (ts - lastFrame > 30) { lastFrame = ts; render(); }   // ~30 frames a second, like the firmware
  requestAnimationFrame(loop);
}

// ------------------------------------------------------------------ touch
function toLogical(e) {
  let px = e.clientX, py = e.clientY;
  if (rot) { const t = px; px = py; py = innerWidth - t; }        // the canvas is drawn turned a quarter
  const k = cv.width / parseFloat(cv.style.width) / scale;
  let x = px * k, y = py * k;
  if (S.rot180) { x = LW - x; y = LH - y; }
  return [x, y];
}
// content -> RoboOS desktop coordinates (null outside it)
function deskXY(x, y) {
  const d = L.desk;
  if (!inR(d, x, y)) return null;
  return [(x - d.x) * DW / d.w, (y - d.y) * DH / d.h];
}
function padKey(id, k) {                    // pointer id now holds key k (or nothing)
  const old = padDown.get(id);
  if (old === k) return;
  if (old) { padDown.delete(id); if (![...padDown.values()].includes(old)) send({t: 'key', k: old, e: 'u'}); }
  if (k) { if (![...padDown.values()].includes(k)) send({t: 'key', k, e: 'd'}); padDown.set(id, k); if (navigator.vibrate) navigator.vibrate(12); }
}
let down = false, deskMoveT = 0, lastDX = -1, lastDY = -1;
function wakeScreen() { if (asleep) { asleep = false; evt('wake'); } }
cv.addEventListener('pointerdown', e => {
  cv.setPointerCapture(e.pointerId);
  if (asleep) { wakeScreen(); return; }
  const [x, y] = toLogical(e);
  if (x < 0 || y < 0 || x > LW || y > LH) return;
  const cy = y - BAR;
  if (page === 'desktop' && !modal && !showImg && y >= BAR) {
    const b = padAt(x, cy);
    if (b) { padKey(e.pointerId, b.k); return; }
  }
  if (down) return;                         // one finger at a time for everything but the pad
  down = true;
  if (modal) {
    down = false;
    const [mx, my] = askXY(x, cy);
    for (const b of modalButtons()) {
      if (mx >= b.x && mx < b.x + b.w && my >= b.y - 4 && my < b.y + b.h + 6) {
        if (modal.id && !modal.local) send({t: 'answer', id: modal.id, choice: b.label});
        if (b.label === 'Open here' && modal.link) window.open(modal.link, '_blank');   // signs in this phone's browser
        modal = null;
        return;
      }
    }
    return;
  }
  if (showImg) { showImg = null; down = false; return; }
  if (y < BAR) {
    down = false;
    if (x > LW - 70) send({t: 'batt_tap'});
    else if (page !== 'face') goBack();
    return;
  }
  if (page === 'face') { down = false; faceTap(x, cy); }
  else if (page === 'menu') { down = false; menuTap(x, cy); }
  else if (page === 'desktop') { const p = deskXY(x, cy); if (p) deskTouch('d', ...p); else down = false; }
  else down = false;
});
cv.addEventListener('pointermove', e => {
  if (padDown.has(e.pointerId)) {           // sliding a thumb across the D-pad
    const [x, y] = toLogical(e), b = padAt(x, y - BAR);
    if (b && !b.pill) padKey(e.pointerId, b.k);
    return;
  }
  if (!down || page !== 'desktop' || modal) return;
  const [x, y] = toLogical(e);
  const d = L.desk;
  deskTouch('m', (x - d.x) * DW / d.w, (y - BAR - d.y) * DH / d.h);
});
const pointerEnd = e => {
  if (padDown.has(e.pointerId)) return padKey(e.pointerId, null);
  if (!down) return;
  down = false;
  if (page !== 'desktop' || modal) return;
  const [x, y] = toLogical(e);
  const d = L.desk;
  deskTouch('u', (x - d.x) * DW / d.w, (y - BAR - d.y) * DH / d.h);
};
cv.addEventListener('pointerup', pointerEnd);
cv.addEventListener('pointercancel', pointerEnd);
function deskTouch(e, x, y) {
  x = Math.round(Math.max(0, Math.min(DW - 1, x))); y = Math.round(Math.max(0, Math.min(DH - 1, y)));
  const t = now();
  if (e === 'm' && (t - deskMoveT < 25 || (Math.abs(x - lastDX) < 2 && Math.abs(y - lastDY) < 2))) return;
  deskMoveT = t; lastDX = x; lastDY = y;
  send({t: 'dt', e, x, y});
}

// ------------------------------------------------------------------ the phone's senses
// control messages (text frames): {"t":"cam"}, {"t":"still"}, {"t":"mic"}
function onControl(d) {
  if (d.t === 'replaced') replaced = true;
  else if (d.t === 'reload') location.reload();          // the robot has a newer page
  else if (d.t === 'cam') { if (d.on) camStart(d); else camStop(); }
  else if (d.t === 'still') still(d);
  else if (d.t === 'mic') { if (d.on) micStart(d.rate || 16000); else micStop(); }
}
const video = document.getElementById('cam');
let camStream = null, camOn = false, camTimer = null, camBusy = false, camCfg = null;
async function openCamera(w, h, facing) {
  return navigator.mediaDevices.getUserMedia({audio: false, video: {facingMode: facing || 'user', width: {ideal: w}, height: {ideal: h}}});
}
async function camStart(d) {
  const was = camCfg && camCfg.facing;
  camCfg = {w: d.w || 320, h: d.h || 240, fps: d.fps || 8, facing: d.facing || 'user', rot: d.rot === 'auto' ? 'auto' : d.rot === 180,
            mirror: d.mirror ?? (d.facing || 'user') === 'user'};
  if (camStream && was && was !== camCfg.facing) {      // the other camera (driving in reverse): reopen
    camStream.getTracks().forEach(t => t.stop()); camStream = null; video.srcObject = null;
  }
  camOn = true;
  try {
    if (!camStream) {
      camStream = await openCamera(Math.max(camCfg.w, 640), Math.max(camCfg.h, 480), camCfg.facing);
      video.srcObject = camStream;
      await video.play();
    }
  } catch (e) {
    camOn = false;
    toast = {msg: 'camera: ' + (e.message || e.name), until: now() + 4000};
    send({t: 'phone', cam_error: String(e.name || e)});
    return;
  }
  clearInterval(camTimer);
  const off = document.createElement('canvas');
  off.width = camCfg.w; off.height = camCfg.h;
  const octx = off.getContext('2d');
  camTimer = setInterval(() => {
    if (camBusy || !video.videoWidth || (ws && ws.bufferedAmount > 1e6)) return;
    camBusy = true;
    cover(octx, video, camCfg.w, camCfg.h, camCfg.mirror, camTurn(camCfg.rot));
    off.toBlob(b => {
      camBusy = false;
      if (b && camOn) b.arrayBuffer().then(buf => sendMedia(1, new Uint8Array(0), buf));
    }, 'image/jpeg', 0.7);
  }, 1000 / camCfg.fps);
}
function cover(c, v, w, h, mirror, rot180) {   // the video filling w x h (crop the sides), mirrored like a selfie,
  const vw = v.videoWidth, vh = v.videoHeight, s = Math.max(w / vw, h / vh);   // turned for an upside-down phone
  c.save();
  if (rot180) { c.translate(w, h); c.rotate(Math.PI); }
  if (mirror) { c.translate(w, 0); c.scale(-1, 1); }
  c.drawImage(v, (w - vw * s) / 2, (h - vh * s) / 2, vw * s, vh * s);
  c.restore();
}
function camStop() {
  camOn = false;
  clearInterval(camTimer); camTimer = null;
  if (camStream) { camStream.getTracks().forEach(t => t.stop()); camStream = null; video.srcObject = null; }
}
async function still(d) {
  const w = d.w || 1280, h = d.h || 720, id = new Uint8Array(new Uint32Array([d.id >>> 0]).buffer);
  let tmp = null;
  try {
    if (!camStream) {
      tmp = await openCamera(w, h, d.facing || 'user');
      video.srcObject = tmp;
      await video.play();
      await new Promise(r => setTimeout(r, 700));      // let the exposure settle
    }
    const vw = video.videoWidth, vh = video.videoHeight, s = Math.min(1, w / vw, h / vh);
    const c = document.createElement('canvas');
    c.width = Math.round(vw * s); c.height = Math.round(vh * s);
    const g = c.getContext('2d');
    if (camTurn(d.rot)) { g.translate(c.width, c.height); g.rotate(Math.PI); }   // an upside-down phone (phone.camera_rotate)
    g.drawImage(video, 0, 0, c.width, c.height);
    const b = await new Promise(r => c.toBlob(r, 'image/jpeg', 0.9));
    sendMedia(3, id, await b.arrayBuffer());
  } catch (e) {
    toast = {msg: 'camera: ' + (e.message || e.name), until: now() + 4000};
    sendMedia(3, id, new ArrayBuffer(0));
  } finally {
    if (tmp) { tmp.getTracks().forEach(t => t.stop()); video.srcObject = camStream; }
  }
}

let micStream = null, micNode = null, micSrc = null;
async function micStart(rate) {
  if (micStream) return;
  try {
    await audioInit();
    micStream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1}});
  } catch (e) {
    micStream = null;
    toast = {msg: 'microphone: ' + (e.message || e.name), until: now() + 4000};
    send({t: 'phone', mic_error: String(e.name || e)});
    return;
  }
  micSrc = actx.createMediaStreamSource(micStream);
  micNode = actx.createScriptProcessor(4096, 1, 1);
  const ratio = actx.sampleRate / rate;
  let carry = new Float32Array(0);
  micNode.onaudioprocess = ev => {
    const inp = ev.inputBuffer.getChannelData(0);
    const x = new Float32Array(carry.length + inp.length);
    x.set(carry); x.set(inp, carry.length);
    const n = Math.floor(x.length / ratio), out = new Int16Array(n);
    for (let i = 0; i < n; i++) {             // average each block of input samples (a simple low-pass + decimate)
      const a = Math.floor(i * ratio), b = Math.floor((i + 1) * ratio);
      let s = 0;
      for (let k = a; k < b; k++) s += x[k];
      const v = s / Math.max(1, b - a);
      out[i] = Math.max(-32768, Math.min(32767, Math.round(v * 32767)));
    }
    carry = x.slice(Math.floor(n * ratio));
    sendMedia(2, new Uint8Array(0), out.buffer);
  };
  const mute = actx.createGain(); mute.gain.value = 0;
  micSrc.connect(micNode); micNode.connect(mute); mute.connect(actx.destination);
  let peak = 0;
  const meter = micNode.onaudioprocess;
  micNode.onaudioprocess = ev => { const d = ev.inputBuffer.getChannelData(0); for (let i = 0; i < d.length; i += 8) peak = Math.max(peak, Math.abs(d[i])); meter(ev); };
  const tr = micStream.getAudioTracks()[0];
  setTimeout(() => {                          // what the microphone gives: all zeros = Android has muted Chrome
    if (!tr) return;
    send({t: 'phone', mic_info: {peak: Math.round(peak * 32767), muted: tr.muted, state: tr.readyState, label: String(tr.label || '').slice(0, 40),
                                  visible: document.visibilityState, audio: actx.state, rate: actx.sampleRate}});
  }, 1500);
}
function micStop() {
  if (micNode) { micNode.disconnect(); micNode.onaudioprocess = null; micNode = null; }
  if (micSrc) { micSrc.disconnect(); micSrc = null; }
  if (micStream) { micStream.getTracks().forEach(t => t.stop()); micStream = null; }
}

// motion sensor -> the CYD's "imu_raw" (MPU-6050 units: 16384 per g, 131 per degree a second)
let motionOk = 'DeviceMotionEvent' in window, imuTimer = null, lastMotion = null;
const onMotion = e => { lastMotion = e; };
// compass: the absolute orientation (alpha/beta/gamma against north and gravity), sent along as "o" in imu_raw;
// robotd turns it into the heading of the robot's front (sensors.py Imu.on_orientation). Chrome on Android only.
let lastOri = null;
const onOri = e => { lastOri = (e.absolute && e.alpha != null) ? [e.alpha, e.beta, e.gamma] : null; };
function imuSet(on, hz) {
  clearInterval(imuTimer); imuTimer = null;
  removeEventListener('devicemotion', onMotion);
  removeEventListener('deviceorientationabsolute', onOri);
  lastOri = null;
  if (!on || !motionOk) return;
  addEventListener('devicemotion', onMotion);
  addEventListener('deviceorientationabsolute', onOri);
  const q = v => Math.max(-32768, Math.min(32767, Math.round(v)));
  imuTimer = setInterval(() => {
    const e = lastMotion;
    if (!e || !e.accelerationIncludingGravity) return;
    const a = e.accelerationIncludingGravity, r = e.rotationRate || {};
    const g = 16384 / 9.80665;
    const m = {t: 'imu_raw', ms: Math.round(now() - t0), a: [q(a.x * g), q(a.y * g), q(a.z * g)],
          g: [q((r.beta || 0) * 131), q((r.gamma || 0) * 131), q((r.alpha || 0) * 131)], tr: 0, ok: 0, fail: 0};
    if (lastOri) m.o = lastOri.map(v => Math.round(v * 10) / 10);
    send(m);
  }, 1000 / Math.min(100, Math.max(5, hz)));
}

// battery
function battWatch() {
  if (!navigator.getBattery) return;
  navigator.getBattery().then(b => {
    const report = () => send({t: 'phone', batt: {pct: Math.round(b.level * 100), charging: b.charging}});
    b.addEventListener('levelchange', report);
    b.addEventListener('chargingchange', report);
    setInterval(report, 60000);
    report();
  }).catch(() => {});
}

// keep the screen on; full screen
let wakeLock = null;
async function keepAwake() {
  try { if ('wakeLock' in navigator && document.visibilityState === 'visible') wakeLock = await navigator.wakeLock.request('screen'); }
  catch (e) { /* not allowed now: tried again when the page is visible */ }
}
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') { keepAwake(); if (actx) actx.resume(); } });
function lockOrientation() {             // works in full screen; otherwise the drawing turns (wantRot)
  const so = screen.orientation;
  if (!so || !document.fullscreenElement) return;
  if (S.orient === 'auto') { if (so.unlock) so.unlock(); }
  else if (so.lock) so.lock(S.orient).catch(() => {});
}
function setOrient(o, flip) {              // o = 'auto' | 'landscape' | 'portrait', each also as 'x-flip'
  // flip: 'auto' = turned by gravity (upTick), true / false = fixed upside down / upright, left out = as is
  if (typeof o === 'string' && o.endsWith(FLIP_WORD)) { o = o.slice(0, -FLIP_WORD.length); flip = true; }
  if (!ORIENTS.includes(o)) return;
  S.orient = o;
  if (flip === 'auto') { S.upauto = true; upCand = null; }
  else if (typeof flip === 'boolean') { S.upauto = false; S.rot180 = flip; }
  saveSettings();
  lockOrientation(); resize();
  tellOrient();
  toast = {msg: {auto: 'Screen turns with the phone', landscape: 'Screen: landscape', portrait: 'Screen: portrait'}[o] +
                (S.upauto ? ', up by gravity' : S.rot180 ? ', fixed upside down' : ', fixed'), until: now() + 2500};
}
function tellOrient() {                    // robotd keeps the choice, so it sticks when this browser forgets it
  send({t: 'cyd_cfg', set: {rot180: S.rot180, orient: S.orient, upauto: S.upauto}});
}

// ------------------------------------------------------------------ which way is up: the motion sensor decides
// Android rotates the page only sometimes (auto-rotate, the orientation lock, full screen, and whether it allows upside
// down at all), so the page does not trust it. The accelerometer says where up really is; screen.orientation.angle says
// where Android thinks up is. From the two (owner, 2026-12-10: the face and the camera disagreed on an upside-down phone):
//  - camDown: Android's up points at the floor. The camera picture comes upright for Android's up, so it is upside
//    down: every frame and photo is turned (phone.camera_rotate "auto", the default).
//  - the face turns itself (S.rot180) the same way while "up by gravity" is on (S.upauto, the default).
// Both wait until gravity has said the same thing for a second, so bumps and wheelies do not turn anything, and keep
// what they have while the phone lies flat.
function gravWatch() {
  if (!('DeviceMotionEvent' in window)) return;
  addEventListener('devicemotion', e => {
    const a = e.accelerationIncludingGravity;
    if (!a || a.x == null) return;
    const v = [a.x, a.y, a.z];
    grav = grav ? grav.map((g, i) => g + (v[i] - g) * 0.1) : v;      // smoothed: gravity, not the bumps
  });
  setInterval(upTick, 200);
}
function osAngle() {
  const so = screen.orientation;
  const a = so && typeof so.angle === 'number' ? so.angle : (typeof window.orientation === 'number' ? window.orientation : 0);
  return ((Math.round(a / 90) * 90) % 360 + 360) % 360;
}
function osUp() {                          // Android's up for this page, in the phone's own axes (x right, y top edge)
  return {0: [0, 1], 90: [1, 0], 180: [0, -1], 270: [-1, 0]}[osAngle()];
}
function upTick() {
  if (!grav) return;
  const m = Math.hypot(grav[0], grav[1], grav[2]);
  const angle = osAngle(), turned = lastAngle !== null && angle !== lastAngle;
  lastAngle = angle;
  if (m < 7.8 || m > 11.8) return;                      // shaken, falling or thrown: decide nothing
  const u = osUp(), s = u[0] * grav[0] + u[1] * grav[1];
  if (Math.abs(s) < 5.5) return;                       // lying flat or on its side: keep what we have
  const down = s < 0;
  // the face is drawn turned a quarter when the browser could not lock the orientation (wantRot): its up is Android's right
  const d = rot ? [u[1], -u[0]] : u, sd = d[0] * grav[0] + d[1] * grav[1];
  const flip = Math.abs(sd) >= 5.5 ? sd < 0 : null;
  const key = down + '/' + flip;
  if (key !== upCand) { upCand = key; upSince = now(); }
  if (!turned && now() - upSince < 1000) return;      // Android just rotated: at once; gravity changed: after a second
  let told = false;
  if (camDown !== down) { camDown = down; told = true; }
  if (S.upauto && flip !== null && flip !== S.rot180) {
    S.rot180 = flip; saveSettings(); layout(); tellOrient(); told = true;
    toast = {msg: flip ? 'Turned the screen: the phone is upside down' : 'Turned the screen upright', until: now() + 2500};
  }
  if (told) send({t: 'phone', up: upInfo()});
}
function upInfo() {                        // for robotd (GET /api/phone): what the page decided and why
  return {angle: osAngle(), quarter: !!rot, flip: S.rot180, auto: S.upauto, cam_down: camDown,
          g: grav ? grav.map(v => Math.round(v * 10) / 10) : null};
}
function camTurn(r) {                      // turn the camera picture 180? r: 'auto' (gravity), true / 180, false / 0
  if (r === 'auto') return camDown === null ? S.rot180 : camDown;
  return r === true || r === 180;
}
document.addEventListener('fullscreenchange', () => { lockOrientation(); resize(); });
function fullscreen(on) {
  const el = document.documentElement;
  if (on && !document.fullscreenElement && el.requestFullscreen) {
    el.requestFullscreen({navigationUI: 'hide'}).then(lockOrientation).catch(() => {});
  }
}

// ------------------------------------------------------------------ start
const wake = document.getElementById('wake');
function showWake(title, sub) {
  wake.querySelector('b').textContent = title;
  wake.querySelector('small').textContent = sub;
  wake.style.display = 'flex';
}
wake.addEventListener('click', () => {
  wake.style.display = 'none';
  if (!ws && replaced) connect();
  audioInit().then(() => send({t: 'phone', audio: audioOk()}));
  keepAwake();
  fullscreen(true);
});
resize();
connect();
battWatch();
gravWatch();
requestAnimationFrame(loop);
