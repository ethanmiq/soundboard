"""Connects the PC app to the cloud relay so a paired phone can control it from anywhere.

The PC opens an outbound WebSocket (no port forwarding, no IPs). Phones pair once with a
QR code or a 6-digit code and then talk to the PC through the relay.
"""
import hashlib
import json
import threading
import time
import urllib.error
import urllib.request

import websocket  # websocket-client


class RelayClient:
    def __init__(self, base_url, device, secret, phone_key, get_state, play, stop_all, on_status=None):
        self.base = base_url.rstrip("/")
        self.device, self.secret, self.phone_key = device, secret, phone_key
        self.get_state, self.play, self.stop_all = get_state, play, stop_all
        self.on_status = on_status or (lambda s: None)
        self.ws = None
        self.connected = False
        self._stop = threading.Event()
        self._last_sent = None
        self._thread = None

    # ---- public
    @property
    def phone_url(self):
        return f"{self.base}/#d={self.device}&k={self.phone_key}"

    @property
    def display_host(self):
        return self.base.split("://", 1)[-1]

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        threading.Thread(target=self._push_loop, daemon=True).start()

    def stop(self):
        self._stop.set()
        if self.ws is not None:
            try:
                self.ws.close()
            except Exception:
                pass

    def set_phone_key(self, key):
        """Rotate the phone key; the relay disconnects every paired phone."""
        self.phone_key = key
        self._send({"t": "hello", "kh": self._kh()})

    def create_pair_code(self):
        body = json.dumps({"d": self.device, "s": self.secret, "k": self.phone_key}).encode()
        req = urllib.request.Request(self.base + "/api/pair-create", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "soundboard"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"relay said {e.code}") from None

    # ---- internals
    def _kh(self):
        return hashlib.sha256(self.phone_key.encode()).hexdigest()

    def _send(self, obj):
        ws = self.ws
        if ws is not None and self.connected:
            try:
                ws.send(json.dumps(obj))
                return True
            except Exception:
                pass
        return False

    def _state_msg(self):
        s = self.get_state()
        return {"t": "state", "clips": s["clips"], "playing": s["playing"]}

    def _push_loop(self):
        while not self._stop.is_set():
            if self.connected:
                msg = self._state_msg()
                if msg != self._last_sent and self._send(msg):
                    self._last_sent = msg
            time.sleep(0.15)

    def _run(self):
        ws_base = self.base.replace("https://", "wss://").replace("http://", "ws://")
        url = f"{ws_base}/ws/pc?d={self.device}&s={self.secret}"
        delay = 1
        while not self._stop.is_set():
            def on_open(ws):
                nonlocal delay
                delay = 1
                self.connected = True
                self._last_sent = None
                ws.send(json.dumps({"t": "hello", "kh": self._kh()}))
                self.on_status("connected")

            def on_message(ws, raw):
                try:
                    m = json.loads(raw)
                except Exception:
                    return
                if m.get("t") == "play" and isinstance(m.get("id"), str):
                    self.play(m["id"])
                elif m.get("t") == "stop":
                    self.stop_all()

            def on_close(ws, code, reason):
                self.connected = False

            def on_error(ws, err):
                self.connected = False

            self.ws = websocket.WebSocketApp(url, on_open=on_open, on_message=on_message,
                                             on_close=on_close, on_error=on_error,
                                             header={"User-Agent": "soundboard"})
            self.ws.run_forever(ping_interval=30, ping_timeout=10)
            self.connected = False
            if self._stop.is_set():
                break
            self.on_status("offline — retrying")
            self._stop.wait(delay)
            delay = min(delay * 2, 30)
