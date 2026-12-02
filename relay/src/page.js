// Phone/tablet page. Plain ES5 + flexbox so it runs on old iOS Safari.
export const PAGE = `<!DOCTYPE html>
<html><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black">
<meta name="apple-mobile-web-app-title" content="Soundboard">
<meta name="theme-color" content="#16181d">
<title>Soundboard</title>
<style>
  * { box-sizing: border-box; -webkit-tap-highlight-color: rgba(0,0,0,0); }
  html, body { margin: 0; min-height: 100%; background: #16181d; color: #e8e8ea;
    font-family: -apple-system, "Helvetica Neue", Helvetica, Arial, sans-serif; }
  body { padding: 14px 10px 10px; -webkit-touch-callout: none; }
  .hide { display: none !important; }
  .bar { display: -webkit-box; display: -webkit-flex; display: flex; -webkit-align-items: center; align-items: center;
    padding: 0 6px 12px; }
  .title { -webkit-flex: 1; flex: 1; font-size: 20px; font-weight: 600; }
  .sub { font-size: 13px; font-weight: 400; color: #8a8f99; margin-left: 6px; }
  .dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%; background: #8a2f2f; margin-right: 8px;
    vertical-align: middle; }
  .dot.on { background: #4caf7d; }
  .stop { border: 0; border-radius: 10px; background: #8a2f2f; color: #fff; font-size: 17px; font-weight: 600;
    padding: 12px 22px; -webkit-appearance: none; }
  .grid { display: -webkit-box; display: -webkit-flex; display: flex; -webkit-flex-wrap: wrap; flex-wrap: wrap;
    -webkit-user-select: none; user-select: none; }
  .tile { width: 25%; padding: 6px; }
  .btn { display: -webkit-box; display: -webkit-flex; display: flex; -webkit-align-items: center; align-items: center;
    -webkit-justify-content: center; justify-content: center; text-align: center; height: 120px; padding: 10px;
    border-radius: 14px; background: #2a2e37; font-size: 18px; font-weight: 600; word-wrap: break-word;
    -webkit-transition: background .1s; transition: background .1s; }
  .btn.down { background: #3d4352; -webkit-transform: scale(.97); transform: scale(.97); }
  .btn.playing { background: #2f6f4f; }
  .off .btn { opacity: .45; }
  .msg { color: #8a8f99; text-align: center; width: 100%; padding: 50px 10px; font-size: 17px; line-height: 1.5; }
  .pair { max-width: 420px; margin: 50px auto 0; text-align: center; padding: 0 16px; }
  .pair h1 { font-size: 26px; margin: 0 0 8px; }
  .pair p { color: #8a8f99; font-size: 16px; line-height: 1.5; margin: 0 0 24px; }
  .code { width: 100%; font-size: 36px; letter-spacing: 10px; text-align: center; padding: 14px; border-radius: 12px;
    border: 2px solid #343946; background: #1f2229; color: #e8e8ea; -webkit-appearance: none; outline: none; }
  .code:focus { border-color: #4caf7d; }
  .go { width: 100%; margin-top: 14px; border: 0; border-radius: 12px; background: #4caf7d; color: #0d1a12;
    font-size: 19px; font-weight: 700; padding: 16px; -webkit-appearance: none; }
  .go[disabled] { opacity: .5; }
  .err { color: #e57373; min-height: 22px; margin-top: 12px; font-size: 15px; }
  .foot { text-align: center; padding: 24px 0 8px; }
  .foot a { color: #5a606b; font-size: 13px; text-decoration: none; }
  @media (max-width: 700px) { .tile { width: 33.333%; } }
  @media (max-width: 480px) { .tile { width: 50%; } .btn { height: 100px; font-size: 16px; } }
</style>
</head><body>

<div id="pairView" class="pair hide">
  <h1>Pair with your PC</h1>
  <p>On your PC, open the Soundboard and click <b>Pair a phone</b>. Then enter the 6-digit code it shows.</p>
  <input id="code" class="code" type="tel" inputmode="numeric" maxlength="7" placeholder="000000" autocomplete="off">
  <button id="go" class="go">Pair</button>
  <div id="err" class="err"></div>
</div>

<div id="boardView" class="hide">
  <div class="bar">
    <div class="title"><span id="dot" class="dot"></span>Soundboard<span id="sub" class="sub">connecting…</span></div>
    <button class="stop" id="stop">Stop all</button>
  </div>
  <div class="grid" id="grid"></div>
  <div class="foot"><a href="#" id="unpair">Unpair this device</a></div>
</div>

<script>
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var store = {
    get: function () { try { return JSON.parse(localStorage.getItem("sb_pair") || "null"); } catch (e) { return null; } },
    set: function (v) { try { localStorage.setItem("sb_pair", JSON.stringify(v)); } catch (e) {} },
    clear: function () { try { localStorage.removeItem("sb_pair"); } catch (e) {} }
  };

  // A QR link carries the pairing in the #fragment (never sent to the server).
  function fromHash() {
    var d = /[#&]d=([A-Za-z0-9_-]+)/.exec(location.hash), k = /[#&]k=([A-Za-z0-9_-]+)/.exec(location.hash);
    return d && k ? { d: d[1], k: k[1] } : null;
  }
  // Keep it in the URL too, so "Add to Home Screen" (separate storage on iOS) stays paired.
  function toHash(p) { try { history.replaceState(null, "", "#d=" + p.d + "&k=" + p.k); } catch (e) { location.hash = "d=" + p.d + "&k=" + p.k; } }

  var pairing = fromHash() || store.get();
  var ws = null, retry = 0, pingTimer = null, sig = "", tiles = {}, pcOnline = false, everOpened = false, fails = 0;

  function show(view) {
    $("pairView").className = view === "pair" ? "pair" : "pair hide";
    $("boardView").className = view === "board" ? "" : "hide";
  }

  function status(text, on) { $("sub").innerHTML = ""; $("sub").appendChild(document.createTextNode(text));
    $("dot").className = on ? "dot on" : "dot"; $("grid").className = on ? "grid" : "grid off"; }

  function send(obj) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); }

  function press(el, fn) {
    var touched = false;
    el.addEventListener("touchstart", function (e) { e.preventDefault(); touched = true; el.className += " down"; fn(); }, false);
    var up = function () { el.className = el.className.replace(/ down/g, ""); };
    el.addEventListener("touchend", up, false);
    el.addEventListener("touchcancel", up, false);
    el.addEventListener("click", function () { if (!touched) fn(); touched = false; }, false);
  }

  function render(clips) {
    var grid = $("grid");
    grid.innerHTML = "";
    tiles = {};
    if (!clips.length) { grid.innerHTML = '<div class="msg">No sounds yet. Add some on your PC.</div>'; return; }
    for (var i = 0; i < clips.length; i++) (function (c) {
      var wrap = document.createElement("div"), b = document.createElement("div");
      wrap.className = "tile"; b.className = "btn";
      b.appendChild(document.createTextNode(c.name));
      wrap.appendChild(b); grid.appendChild(wrap); tiles[c.id] = b;
      press(b, function () { send({ t: "play", id: c.id }); });
    })(clips[i]);
  }

  function setPlaying(list) {
    var on = {};
    for (var i = 0; i < list.length; i++) on[list[i]] = true;
    for (var id in tiles) { var b = tiles[id], cls = b.className.replace(/ playing/g, ""); b.className = on[id] ? cls + " playing" : cls; }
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
      if (m.t === "pc") { pcOnline = m.online; status(m.online ? "connected" : "PC is offline", m.online); }
      else if (m.t === "state") {
        if (!pcOnline) { pcOnline = true; status("connected", true); }
        var s = JSON.stringify(m.clips); if (s !== sig) { sig = s; render(m.clips); }
        setPlaying(m.playing || []);
      }
    };
    ws.onclose = function (e) {
      clearInterval(pingTimer);
      if (e.code === 4001) return unpair("This device was unpaired from the PC. Pair again to keep using it.");
      if (!everOpened && ++fails >= 3) {
        // Handshake keeps failing: the pairing is probably no longer valid.
        return unpair("Couldn't connect with this pairing. Pair again with a new code.");
      }
      status("reconnecting…", false);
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

  function start() { store.set(pairing); toHash(pairing); show("board"); status("connecting…", false); everOpened = false; fails = 0; connect(); }

  $("go").onclick = function () {
    var code = $("code").value.replace(/\\D/g, "");
    if (code.length !== 6) { $("err").innerHTML = "Enter the 6 digits shown on your PC."; return; }
    $("go").disabled = true; $("err").innerHTML = "";
    var x = new XMLHttpRequest();
    x.open("POST", "/api/pair", true);
    x.setRequestHeader("Content-Type", "application/json");
    x.onreadystatechange = function () {
      if (x.readyState !== 4) return;
      $("go").disabled = false;
      var r; try { r = JSON.parse(x.responseText); } catch (e) { r = { error: "Couldn't reach the server. Check your connection." }; }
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
