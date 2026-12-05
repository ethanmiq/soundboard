// Phone/tablet page. Plain ES5 + flexbox so it runs on old iOS Safari.
// Same visual language as the desktop app: warm graphite chassis, one colour per pad,
// dim when idle and fully lit while the sound plays.
export const PAGE = `<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Soundboard">
<meta name="theme-color" content="#34312D">
<link rel="icon" href="/favicon.ico" sizes="48x48">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<title>Soundboard</title>
<style>
  * { box-sizing: border-box; -webkit-tap-highlight-color: rgba(0,0,0,0); }
  html, body { margin: 0; min-height: 100%; background: #34312D; color: #EDE6DA;
    font-family: "DIN Alternate", Bahnschrift, "Avenir Next Condensed", "Helvetica Neue", Arial, sans-serif;
    -webkit-font-smoothing: antialiased; -webkit-text-size-adjust: 100%; }
  body { padding: 18px 14px 14px; padding-top: calc(18px + env(safe-area-inset-top));
    -webkit-touch-callout: none; }
  .hide { display: none !important; }

  .bar { display: -webkit-box; display: -webkit-flex; display: flex;
    -webkit-align-items: center; align-items: center; padding: 0 6px 16px; }
  .title { -webkit-flex: 1; flex: 1; }
  .title h1 { margin: 0; font-size: 26px; font-weight: 700; letter-spacing: -0.01em; }
  .state { margin-top: 3px; font-size: 14px; color: #A79E90; }
  .state:before { content: ""; display: inline-block; width: 8px; height: 8px; border-radius: 4px;
    background: #A79E90; margin-right: 7px; vertical-align: 1px; }
  .state.on { color: #5FC7A0; }
  .state.on:before { background: #5FC7A0; }

  .stop { touch-action: manipulation; border: 0; border-radius: 12px; background: #8E423F; color: #EDE6DA; font: inherit;
    font-size: 18px; font-weight: 700; padding: 15px 24px; -webkit-appearance: none; }
  .stop:active { background: #B5463F; }

  .grid { display: -webkit-box; display: -webkit-flex; display: flex;
    -webkit-flex-wrap: wrap; flex-wrap: wrap; -webkit-user-select: none; user-select: none; }
  .cell { width: 25%; padding: 6px; }
  .pad { position: relative; height: 132px; padding: 16px 16px 14px; border-radius: 14px; overflow: hidden; touch-action: manipulation;
    color: #EDE6DA; -webkit-transition: -webkit-transform .08s; transition: transform .08s; }
  .pad .lip { position: absolute; left: 14px; right: 14px; top: 0; height: 4px; border-radius: 0 0 3px 3px; }
  .pad .name { font-size: 20px; font-weight: 700; line-height: 1.15; word-wrap: break-word;
    max-height: 70px; overflow: hidden; }
  .pad .len { position: absolute; right: 16px; bottom: 14px; font-size: 14px; opacity: .7; }
  .pad .run { position: absolute; left: 8px; right: 8px; bottom: 6px; height: 3px; border-radius: 2px;
    background: rgba(30,28,26,.25); display: none; }
  .pad .run i { display: block; height: 3px; width: 0; border-radius: 2px; background: #1E1C1A; }
  .group { width: 100%; padding: 14px 8px 2px; font-size: 15px; font-weight: 700; color: #A79E90; }
  .group:first-child { padding-top: 2px; }
  .group .star { width: 15px; height: 15px; fill: #F2A541; margin-right: 6px; vertical-align: -2px; }
  .pad .star { position: absolute; top: 14px; right: 14px; width: 18px; height: 18px; fill: #F2A541; }
  .pad.lit .star { fill: #1E1C1A; }
  .pad.fav .name { margin-right: 22px; }
  .pad.down { -webkit-transform: scale(.965); transform: scale(.965); }
  .pad.lit { color: #1E1C1A; }
  .pad.lit .lip { display: none; }
  .pad.lit .run { display: block; }
  .pad.lit .len { opacity: .65; }
  .off .pad { opacity: .45; }

  .msg { width: 100%; padding: 40px 8px; color: #A79E90; font-size: 18px; line-height: 1.5; }
  .msg b { display: block; color: #EDE6DA; font-size: 22px; margin-bottom: 4px; }

  .pair { max-width: 440px; margin: 9vh auto 0; padding: 0 10px; }
  .pair h1 { font-size: 32px; font-weight: 700; margin: 0 0 10px; letter-spacing: -0.01em; }
  .pair p { color: #A79E90; font-size: 17px; line-height: 1.5; margin: 0 0 26px; }
  .code { width: 100%; font: inherit; font-size: 44px; font-weight: 700; letter-spacing: 12px; text-align: center;
    padding: 16px 0 14px 12px; border-radius: 14px; border: 2px solid #524D46; background: #2A2825;
    color: #F2A541; -webkit-appearance: none; outline: none; }
  .code::-webkit-input-placeholder { color: #524D46; }
  .code:focus { border-color: #F2A541; }
  .go { width: 100%; margin-top: 14px; border: 0; border-radius: 14px; background: #F2A541; color: #1E1C1A;
    font: inherit; font-size: 20px; font-weight: 700; padding: 18px; -webkit-appearance: none; }
  .go:active { background: #F6B964; }
  .go[disabled] { opacity: .5; }
  .err { color: #F08A8D; min-height: 24px; margin-top: 14px; font-size: 16px; line-height: 1.4; }

  .foot { padding: 28px 6px 6px; }
  .foot a { color: #7C7469; font-size: 14px; text-decoration: none; }

  @media (max-width: 760px) { .cell { width: 33.333%; } }
  @media (max-width: 520px) { .cell { width: 50%; } .pad { height: 112px; } .pad .name { font-size: 18px; }
    .title h1 { font-size: 22px; } .stop { padding: 13px 18px; font-size: 16px; } }
  @media (prefers-reduced-motion: reduce) { .pad { -webkit-transition: none; transition: none; } }
</style>
</head><body>

<div id="pairView" class="pair hide">
  <h1>Pair with your PC</h1>
  <p>On your PC, open the soundboard and click <b>Pair a phone</b>. Type the 6-digit number it shows.</p>
  <input id="code" class="code" type="tel" inputmode="numeric" maxlength="7" placeholder="000000"
    autocomplete="off" aria-label="Pairing number">
  <button id="go" class="go">Pair</button>
  <div id="err" class="err" role="alert"></div>
</div>

<div id="boardView" class="hide">
  <div class="bar">
    <div class="title"><h1>Soundboard</h1><div id="state" class="state">Connecting…</div></div>
    <button class="stop" id="stop">Stop all</button>
  </div>
  <div class="grid" id="grid"></div>
  <div class="foot"><a href="#" id="unpair">Unpair this device</a></div>
</div>

<script>
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var CHASSIS = [64, 60, 55]; // panel colour that idle pads are tinted from
  var store = {
    get: function () { try { return JSON.parse(localStorage.getItem("sb_pair") || "null"); } catch (e) { return null; } },
    set: function (v) { try { localStorage.setItem("sb_pair", JSON.stringify(v)); } catch (e) {} },
    clear: function () { try { localStorage.removeItem("sb_pair"); } catch (e) {} }
  };

  function hex(c) { c = c.replace("#", ""); return [parseInt(c.substr(0, 2), 16), parseInt(c.substr(2, 2), 16), parseInt(c.substr(4, 2), 16)]; }
  function mixc(a, b, t) { return "rgb(" + Math.round(a[0] + (b[0] - a[0]) * t) + "," + Math.round(a[1] + (b[1] - a[1]) * t) + "," + Math.round(a[2] + (b[2] - a[2]) * t) + ")"; }
  function len(d) { if (!d) return ""; if (d < 10) return d.toFixed(1) + " s"; var m = Math.floor(d / 60), s = Math.floor(d % 60); return m + ":" + (s < 10 ? "0" : "") + s; }

  // The QR link carries the pairing in the #fragment, which is never sent to the server.
  function fromHash() {
    var d = /[#&]d=([A-Za-z0-9_-]+)/.exec(location.hash), k = /[#&]k=([A-Za-z0-9_-]+)/.exec(location.hash);
    return d && k ? { d: d[1], k: k[1] } : null;
  }
  // Keep it in the URL too, so Add to Home Screen (separate storage on iOS) stays paired.
  function toHash(p) { try { history.replaceState(null, "", "#d=" + p.d + "&k=" + p.k); } catch (e) { location.hash = "d=" + p.d + "&k=" + p.k; } }

  var pairing = fromHash() || store.get();
  var ws = null, retry = 0, pingTimer = null, sig = "", pads = {}, pcOnline = false, everOpened = false, fails = 0;

  function show(view) {
    $("pairView").className = view === "pair" ? "pair" : "pair hide";
    $("boardView").className = view === "board" ? "" : "hide";
  }

  function status(text, on) {
    var s = $("state"); s.innerHTML = ""; s.appendChild(document.createTextNode(text));
    s.className = on ? "state on" : "state"; $("grid").className = on ? "grid" : "grid off";
  }

  function send(obj) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); }

  // A pad fires when a finger lifts without having moved, so dragging across the pads scrolls the page
  // instead of playing whatever was touched first. Mouse and keyboard still use the plain click.
  function press(el, fn) {
    var touched = false, live = false, x0 = 0, y0 = 0;
    var up = function () { el.className = el.className.replace(/ down/g, ""); };
    el.addEventListener("touchstart", function (e) {
      if (e.touches.length > 1) { live = false; up(); return; }
      touched = true; live = true; x0 = e.touches[0].clientX; y0 = e.touches[0].clientY;
      el.className += " down";
    }, false);
    el.addEventListener("touchmove", function (e) {
      var t = e.touches[0];
      if (live && (Math.abs(t.clientX - x0) > 10 || Math.abs(t.clientY - y0) > 10)) { live = false; up(); }
    }, false);
    el.addEventListener("touchend", function (e) {
      up();
      if (live) { live = false; e.preventDefault(); fn(); }  // preventDefault stops the click that follows
    }, false);
    el.addEventListener("touchcancel", function () { live = false; up(); }, false);
    el.addEventListener("click", function () { if (!touched) fn(); touched = false; }, false);
  }

  var STAR = '<svg class="star" viewBox="0 0 20 20" aria-hidden="true"><path d="M10 1.5l2.6 5.6 6.1.7-4.5 4.2 1.2 6L10 15l-5.4 3 1.2-6L1.3 7.8l6.1-.7z"/></svg>';

  function paint(p) {
    p.el.style.backgroundColor = p.lit ? p.color : mixc(CHASSIS, p.rgb, 0.2);
  }

  function render(clips) {
    var grid = $("grid");
    grid.innerHTML = "";
    pads = {};
    if (!clips.length) {
      grid.innerHTML = '<div class="msg"><b>No sounds yet</b>Add some on your PC and they appear here as pads.</div>';
      return;
    }
    // favorites come first from the PC; give them and the rest a heading when there are both
    var nfav = 0;
    for (var k = 0; k < clips.length; k++) if (clips[k].fav) nfav++;
    var split = nfav > 0 && nfav < clips.length;
    function heading(text, star) {
      var h = document.createElement("div");
      h.className = "group";
      h.innerHTML = star ? STAR : "";
      h.appendChild(document.createTextNode(text));
      grid.appendChild(h);
    }
    for (var i = 0; i < clips.length; i++) (function (c, i) {
      if (split && i === 0) heading("Favorites", true);
      if (split && i === nfav) heading("Other sounds", false);
      var cell = document.createElement("div"), el = document.createElement("div");
      var color = c.color || "#F2A541";
      cell.className = "cell"; el.className = c.fav ? "pad fav" : "pad";
      el.innerHTML = '<span class="lip"></span><div class="name"></div><span class="len"></span><span class="run"><i></i></span>' +
        (c.fav ? STAR : "");
      el.childNodes[0].style.backgroundColor = color;
      el.childNodes[1].appendChild(document.createTextNode(c.name));
      el.childNodes[2].appendChild(document.createTextNode(len(c.dur)));
      cell.appendChild(el); grid.appendChild(cell);
      var p = { el: el, bar: el.childNodes[3].firstChild, color: color, rgb: hex(color), dur: c.dur || 0, lit: false, fav: !!c.fav };
      pads[c.id] = p; paint(p);
      press(el, function () { send({ t: "play", id: c.id }); });
    })(clips[i], i);
  }

  function light(p, on) {
    if (on === p.lit) { if (on && p.restart) run(p); return; }
    p.lit = on;
    p.el.className = "pad" + (p.fav ? " fav" : "") + (on ? " lit" : "");
    paint(p);
    if (on) run(p);
  }

  // The bar runs for the clip's length; it shows roughly how long the sound has left.
  function run(p) {
    var b = p.bar;
    b.style.webkitTransition = b.style.transition = "none";
    b.style.width = "0";
    b.offsetWidth; // restart the transition
    var t = "width " + Math.max(0.1, p.dur) + "s linear";
    b.style.webkitTransition = b.style.transition = t;
    b.style.width = "100%";
  }

  function setPlaying(list) {
    var on = {};
    for (var i = 0; i < list.length; i++) on[list[i]] = true;
    for (var id in pads) light(pads[id], !!on[id]);
  }

  function connect() {
    var proto = location.protocol === "https:" ? "wss://" : "ws://";
    ws = new WebSocket(proto + location.host + "/ws/phone?d=" + pairing.d + "&k=" + pairing.k);
    ws.onopen = function () {
      retry = 0; fails = 0; everOpened = true;
      clearInterval(pingTimer);
      pingTimer = setInterval(function () { send({ t: "ping" }); }, 25000);
    };
    ws.onmessage = function (e) {
      var m; try { m = JSON.parse(e.data); } catch (x) { return; }
      if (m.t === "pc") { pcOnline = m.online; status(m.online ? "Connected to your PC" : "Your PC is offline. Open the soundboard on it.", m.online); }
      else if (m.t === "state") {
        if (!pcOnline) { pcOnline = true; status("Connected to your PC", true); }
        var s = JSON.stringify(m.clips); if (s !== sig) { sig = s; render(m.clips); }
        setPlaying(m.playing || []);
      }
    };
    ws.onclose = function (e) {
      clearInterval(pingTimer);
      if (e.code === 4001) return unpair("This device was unpaired from your PC. Pair again to keep using it.");
      if (!everOpened && ++fails >= 3) return unpair("This pairing no longer works. Pair again with a new number.");
      status("Reconnecting…", false);
      retry = Math.min(retry + 1, 6);
      setTimeout(connect, 500 * Math.pow(2, retry - 1));
    };
  }

  function unpair(why) {
    if (ws) { ws.onclose = null; try { ws.close(); } catch (e) {} }
    store.clear(); pairing = null;
    try { history.replaceState(null, "", location.pathname); } catch (e) { location.hash = ""; }
    $("err").innerHTML = ""; if (why) $("err").appendChild(document.createTextNode(why));
    show("pair");
  }

  function start() { store.set(pairing); toHash(pairing); show("board"); status("Connecting…", false); everOpened = false; fails = 0; connect(); }

  $("go").onclick = function () {
    var code = $("code").value.replace(/\\D/g, "");
    $("err").innerHTML = "";
    if (code.length !== 6) { $("err").appendChild(document.createTextNode("Type all 6 digits shown on your PC.")); return; }
    $("go").disabled = true;
    var x = new XMLHttpRequest();
    x.open("POST", "/api/pair", true);
    x.setRequestHeader("Content-Type", "application/json");
    x.onreadystatechange = function () {
      if (x.readyState !== 4) return;
      $("go").disabled = false;
      var r; try { r = JSON.parse(x.responseText); } catch (e) { r = { error: "Couldn't reach the server. Check your connection and try again." }; }
      if (r.error) { $("err").appendChild(document.createTextNode(r.error)); return; }
      $("code").value = ""; pairing = { d: r.d, k: r.k }; start();
    };
    x.send(JSON.stringify({ code: code }));
  };
  $("code").addEventListener("keyup", function (e) { if (e.keyCode === 13) $("go").onclick(); }, false);
  press($("stop"), function () { send({ t: "stop" }); });
  $("unpair").onclick = function (e) { e.preventDefault(); if (confirm("Unpair this device?")) unpair(""); };

  if (pairing) start(); else show("pair");
})();
</script>
</body></html>`;
