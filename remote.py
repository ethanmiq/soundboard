"""Tiny LAN web server so a phone/tablet can trigger clips.

Open http://<pc-ip-or-hostname>/?k=<key> on the iPad once. The key is then also kept in a
cookie, so the bare address works afterwards. The page is plain ES5 + flexbox so it works
on old iOS Safari. Every request must carry the key (query or cookie), so only devices you
gave the link to can play sounds.
"""
import hmac
import json
from http.cookies import SimpleCookie
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent; just picks the LAN interface
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


class RemoteServer:
    def __init__(self, port, key, get_state, play, stop_all, hostname="", fallback_port=8765):
        self.port, self.key, self.hostname, self.fallback_port = port, key, hostname, fallback_port
        self.get_state, self.play, self.stop_all = get_state, play, stop_all
        self.httpd = None

    @property
    def url(self):
        host = self.hostname or lan_ip()
        port = "" if self.port == 80 else f":{self.port}"
        return f"http://{host}{port}/?k={self.key}"

    def start(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _authed(self, q):
                key = q.get("k", [""])[0]
                if not key:
                    try:
                        c = SimpleCookie(self.headers.get("Cookie", ""))
                        key = c["sb_key"].value if "sb_key" in c else ""
                    except Exception:
                        key = ""
                return hmac.compare_digest(key, server.key)

            def _send(self, code, body, ctype="application/json", cookie=False):
                data = body.encode("utf-8") if isinstance(body, str) else body
                self.send_response(code)
                if cookie:
                    self.send_header("Set-Cookie", f"sb_key={server.key}; Max-Age=31536000; Path=/; "
                                                   "SameSite=Strict; HttpOnly")
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if not self._authed(q):
                    return self._send(403, LOCKED, "text/html; charset=utf-8")
                if u.path == "/":
                    return self._send(200, PAGE, "text/html; charset=utf-8", cookie="k" in q)
                if u.path == "/api/state":
                    return self._send(200, json.dumps(server.get_state()))
                self._send(404, "{}")

            def do_POST(self):
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if not self._authed(q):
                    return self._send(403, "{}")
                if u.path.startswith("/api/play/"):
                    server.play(u.path[len("/api/play/"):])
                    return self._send(200, "{}")
                if u.path == "/api/stop":
                    server.stop_all()
                    return self._send(200, "{}")
                self._send(404, "{}")

        try:
            self.httpd = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        except OSError:
            if not self.fallback_port or self.fallback_port == self.port:
                raise
            self.port = self.fallback_port  # e.g. port 80 already taken
            self.httpd = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


LOCKED = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Soundboard</title></head>
<body style="background:#34312D;color:#EDE6DA;font-family:-apple-system,Helvetica,Arial,sans-serif;
text-align:center;padding:60px 20px">
<h2>This device isn't paired yet</h2>
<p style="color:#A79E90">On the PC, open the soundboard's Settings and use <b>Copy link</b>.
Open that link here once. After that, the plain address works.</p></body></html>"""

PAGE = r"""<!DOCTYPE html>
<html><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black">
<meta name="apple-mobile-web-app-title" content="Soundboard">
<title>Soundboard</title>
<style>
  * { box-sizing: border-box; -webkit-tap-highlight-color: rgba(0,0,0,0); -webkit-user-select: none; user-select: none; }
  html, body { margin: 0; height: 100%; background: #34312D; color: #EDE6DA;
    font-family: "DIN Alternate", Bahnschrift, "Avenir Next Condensed", "Helvetica Neue", Arial, sans-serif; }
  body { padding: 14px 10px 10px; -webkit-touch-callout: none; }
  .bar { display: -webkit-box; display: -webkit-flex; display: flex; -webkit-align-items: center; align-items: center;
    padding: 0 6px 12px; }
  .title { -webkit-flex: 1; flex: 1; font-size: 20px; font-weight: 600; }
  .dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%; background: #555; margin-right: 8px;
    vertical-align: middle; }
  .dot.on { background: #5FC7A0; }
  .stop { border: 0; border-radius: 10px; background: #8E423F; color: #fff; font-size: 17px; font-weight: 600;
    padding: 12px 22px; -webkit-appearance: none; }
  .stop:active { background: #B5463F; }
  .grid { display: -webkit-box; display: -webkit-flex; display: flex; -webkit-flex-wrap: wrap; flex-wrap: wrap; }
  .tile { width: 25%; padding: 6px; }
  .btn { display: -webkit-box; display: -webkit-flex; display: flex; -webkit-align-items: center; align-items: center;
    -webkit-justify-content: center; justify-content: center; text-align: center; height: 120px; padding: 10px;
    border-radius: 14px; background: #4A4640; font-size: 18px; font-weight: 600; word-wrap: break-word;
    -webkit-transition: background .1s; transition: background .1s; }
  .btn.down { background: #5A554D; -webkit-transform: scale(.97); transform: scale(.97); }
  .btn.playing { background: #F2A541; color: #1E1C1A; }
  .empty { color: #A79E90; text-align: center; width: 100%; padding: 60px 0; font-size: 17px; }
  @media (max-width: 700px) { .tile { width: 33.333%; } }
  @media (max-width: 480px) { .tile { width: 50%; } .btn { height: 100px; font-size: 16px; } }
</style>
</head><body>
<div class="bar">
  <div class="title"><span id="dot" class="dot"></span>Soundboard</div>
  <button class="stop" id="stop">Stop all</button>
</div>
<div class="grid" id="grid"></div>
<script>
(function () {
  var m = /[?&]k=([^&]+)/.exec(location.search);
  var key = m ? m[1] : "";
  var grid = document.getElementById("grid");
  var dot = document.getElementById("dot");
  var sig = "";
  var tiles = {};

  function req(method, path, cb) {
    var x = new XMLHttpRequest();
    x.open(method, key ? path + (path.indexOf("?") < 0 ? "?" : "&") + "k=" + key : path, true);
    x.timeout = 3000;
    x.onreadystatechange = function () {
      if (x.readyState !== 4) return;
      if (cb) cb(x.status === 200 ? x.responseText : null);
    };
    x.send(method === "POST" ? "" : null);
  }

  function press(el, fn) {
    // touchstart fires instantly (no 300ms click delay on old iOS)
    var touched = false;
    el.addEventListener("touchstart", function (e) {
      e.preventDefault(); touched = true; el.className += " down"; fn();
    }, false);
    el.addEventListener("touchend", function () { el.className = el.className.replace(/ down/g, ""); }, false);
    el.addEventListener("touchcancel", function () { el.className = el.className.replace(/ down/g, ""); }, false);
    el.addEventListener("click", function () { if (!touched) fn(); touched = false; }, false);
  }

  function render(clips) {
    grid.innerHTML = "";
    tiles = {};
    if (!clips.length) {
      grid.innerHTML = '<div class="empty">No sounds yet. Add some on the PC.</div>';
      return;
    }
    for (var i = 0; i < clips.length; i++) {
      (function (c) {
        var wrap = document.createElement("div");
        wrap.className = "tile";
        var b = document.createElement("div");
        b.className = "btn";
        b.appendChild(document.createTextNode(c.name));
        wrap.appendChild(b);
        grid.appendChild(wrap);
        tiles[c.id] = b;
        press(b, function () { req("POST", "/api/play/" + encodeURIComponent(c.id)); });
      })(clips[i]);
    }
  }

  function poll() {
    req("GET", "/api/state", function (txt) {
      if (txt === null) { dot.className = "dot"; setTimeout(poll, 1500); return; }
      dot.className = "dot on";
      var s = JSON.parse(txt);
      var newSig = JSON.stringify(s.clips);
      if (newSig !== sig) { sig = newSig; render(s.clips); }
      var playing = {};
      for (var i = 0; i < s.playing.length; i++) playing[s.playing[i]] = true;
      for (var id in tiles) {
        var b = tiles[id], cls = b.className.replace(/ playing/g, "");
        b.className = playing[id] ? cls + " playing" : cls;
      }
      setTimeout(poll, 400);
    });
  }

  press(document.getElementById("stop"), function () { req("POST", "/api/stop"); });
  poll();
})();
</script>
</body></html>
"""
