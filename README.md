# Soundboard

A small Windows soundboard that plays audio clips **through your microphone** (Discord, games, Teams, etc.) while you hear them too. It includes a touch-friendly **web remote**, so an old iPad or phone on your desk can work as a button pad.

- Plays WAV, MP3, OGG, FLAC and OPUS. Clips are resampled automatically to match the output device.
- Global hotkeys per clip, plus a "stop all" hotkey.
- Separate volumes for what goes to the mic and what you hear, plus per-clip volume.
- Optional mic passthrough for virtual-cable setups.
- A LAN web remote secured with a key. It works on old iOS Safari.

## Install

Requires Windows and Python 3.10+.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

Double-click `Soundboard.vbs` to launch the app without a console window. You can also run `.venv\Scripts\python soundboard.py`.

## Getting audio into your mic

Clips are played into an output device that feeds a microphone input. Choose it in **Settings → Send to mic via**.

| Setup | "Send to mic via" | Mic passthrough | Input to pick in Discord/games |
|---|---|---|---|
| **SteelSeries Sonar** | SteelSeries Sonar - Microphone | off (Sonar already mixes your mic in) | SteelSeries Sonar - Microphone |
| **[VB-Audio Virtual Cable](https://vb-audio.com/Cable/)** | CABLE Input | your real mic | CABLE Output |

The app auto-selects either of these on first run if it finds one. **Monitor on** is where you hear clips. Untick **Hear it** to mute them locally.

## Using it

- **+ Add sounds** copies files into `sounds/`.
- **Left-click** a tile to play it. Clicking it again restarts it.
- **Right-click** a tile to rename it, set or clear a global hotkey, change its volume (0–200%), reorder it, or remove it.
- **Stop hotkey** sets a global key that stops everything.

Global hotkeys don't fire while an app running as administrator has focus, unless the soundboard is also run as administrator.

Settings and the clip list are saved in `config.json`. That file is git-ignored because it holds your remote key.

## Web remote (iPad / phone)

While the app is open, it serves a touch page on your LAN. It uses port 80, or 8765 if port 80 is taken.

1. Open **Settings → iPad remote → Copy link**. The link looks like `http://<your-pc>/?k=<key>`.
2. Open that link once on the tablet. The key is then remembered, so the plain address works afterwards.
3. In Safari, tap **Share → Add to Home Screen** to get a full-screen button pad.

Tiles turn green while their clip is playing, and new clips show up on the remote within a second. **New link (revoke old)** issues a fresh key, and every paired device has to re-pair.

**Nicer address:** if you run local DNS (Pi-hole, router, etc.), add an A record such as `soundboard.example.com` → your PC's IP. Then put that name in **Settings → Remote hostname**. Your PC needs a static IP or a DHCP reservation for this to keep working.

**Firewall:** Windows asks to allow Python the first time the remote starts. Allow it on your private network. If you clicked away from the prompt, add an inbound rule for TCP port 80 (or 8765).

## Files

- `soundboard.py` contains the app: GUI, audio engine and hotkeys.
- `remote.py` contains the web remote server and page.
