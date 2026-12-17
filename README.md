# Soundboard

A small Windows soundboard that plays audio clips **through your microphone** (Discord, games, Teams, etc.) while you hear them too. A phone or tablet can control it like an app: pair it once with a QR code or a 6-digit code, with no port forwarding and no IP addresses. It works on Wi-Fi or cellular.

- Plays WAV, MP3, OGG, FLAC, OPUS and M4A, and pulls the sound out of videos (MP4, MOV, MKV, WebM, AVI and more). Clips are resampled automatically to match the output device.
- Global hotkeys per clip, plus a "stop all" hotkey.
- Separate volumes for what goes to the mic and what you hear, plus per-clip volume.
- Optional mic passthrough for virtual-cable setups.
- A phone remote through a small Cloudflare relay. It works on old iOS Safari, and you can add it to the Home Screen.

## Install (for friends)

You don't need Python for this. Download it from **https://downloads.ethmai.com**.

1. Open `Soundboard-x.y.z-setup.exe` and click through it. It installs just for you, with no admin password, into `%LOCALAPPDATA%\Programs\Soundboard`, and adds Soundboard to the Start menu (and the desktop, if you leave that ticked).
2. Windows may show **Windows protected your PC** while the app is new. Click **More info → Run anyway**.
3. If you don't have SteelSeries Sonar, the app walks you through installing the free [VB-Audio Virtual Cable](https://vb-audio.com/Cable/). Then pick **CABLE Output** as your mic in Discord or your game.
4. Click **Add sounds** to make your own board, and **Pair a phone** to control it from your phone.

When a new version is out, an **Update to x.y.z** button appears at the top of the app. It downloads the new version, checks it against the published SHA-256, swaps the files and reopens. Your settings and sounds are kept in `%APPDATA%\Soundboard`, so updates never touch them. **Settings → Open sounds folder** opens it.

To remove Soundboard, uninstall it from **Settings → Apps → Installed apps** like any other app. It asks whether to delete your sounds and settings too.

Prefer no installer? The download page also has a portable zip: unzip it anywhere and open `Soundboard\Soundboard.exe`, keeping the folder together. The first time a portable copy updates itself, it becomes an installed copy in the same folder.

## Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by [SignPath Foundation](https://signpath.org).

- Committers and reviewers: [ethanmiq](https://github.com/ethanmiq)
- Approvers: [ethanmiq](https://github.com/ethanmiq)

Signed releases are built from this repository by the [Build and release](.github/workflows/release.yml) workflow on GitHub-hosted runners, and every signing request is approved by hand. Only `Soundboard.exe` and the `Soundboard-x.y.z-setup.exe` installer are signed with this certificate. The bundled libraries (Python, NumPy, PortAudio, libsndfile, FFmpeg through PyAV, and the rest of `requirements.txt`) are shipped as their upstream projects publish them.

## Privacy

Soundboard keeps your sounds and settings on your PC. It contacts other systems only for features you use:

- **Phone remote:** when you pair a phone, the app connects to the relay at soundboard.ethmai.com and sends the names, colors and lengths of your clips and which one is playing, so the phone can show them. Your sound files never leave your PC. Until you pair a phone, the app doesn't contact the relay at all, and **Unpair all phones** disconnects it again.
- **Update check:** when the app opens, it asks downloads.ethmai.com for the newest version number, sending only the app's own version. You can turn this off in **Settings → Updates**.

Both services are covered by the [ethmai.com privacy policy](https://ethmai.com/privacy).

## Build and publish a release

`.\build.ps1` builds `dist\Soundboard\` and `dist\Soundboard-windows.zip` (about 50 MB) on your own PC for testing, plus `dist\Soundboard-x.y.z-setup.exe` if [Inno Setup 6](https://jrsoftware.org/isinfo.php) is installed. The installer script is [installer/soundboard.iss](installer/soundboard.iss).

Releases are built by GitHub Actions so they can be signed:

1. Bump `VERSION` at the top of `soundboard.py` and commit.
2. Tag and push: `git tag v1.0.3; git push origin main v1.0.3`. The [workflow](.github/workflows/release.yml) builds the app on a GitHub-hosted runner, sends it to SignPath for signing, wraps the signed app in the installer, signs that too, and attaches the installer and the portable zip to a GitHub Release.
3. Approve the two signing requests in SignPath (app, then installer) when it asks.
4. Copy the release to the download site: `.\publish.ps1 -FromRelease -Notes "What changed|Another change"`. This uploads the installer, the zip and `soundboard/latest.json` (version, notes, and each file's size and SHA-256) to the `ethmai-downloads` R2 bucket, and every installed copy's update button picks it up. The site itself is in the separate `downloads` repo.

## Install from source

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

- **Add sounds** copies audio files into `sounds/`. If you pick a video, its sound is extracted in the background, with progress shown at the bottom of the window, and saved as a FLAC file. Video support uses PyAV, which bundles FFmpeg, so there's nothing extra to install.
- **Left-click** a tile to play it. Clicking it again restarts it.
- **Trim:** files longer than 15 seconds open in the trimmer as soon as you add them. Any clip can be trimmed later with **right-click → Trim…**. In the trimmer:
  - Drag across the waveform to select, drag the white handles to adjust, or type exact start and end times.
  - Scroll to zoom, and press **Space** to preview. The preview plays on your monitor device, not your mic.
  - Set fade-in and fade-out to avoid clicks.

  Saving writes just the selection to `sounds/trimmed/` and keeps the original, so you can re-trim later or use **Undo trim**.
- **Click** a tile to play it, and click it again while it plays to stop it. Taps on a paired phone work the same way. A hotkey pressed again restarts the clip instead.
- **Favorites:** click the star in a tile's corner (or right-click → Add to favorites) to pin it. Favorites sit in their own group at the top, on your phone too.
- **Search:** type in the search box, or press Ctrl+F, to show only the sounds whose names match. Esc clears it.
- **Right-click** a tile to rename it, set or clear a global hotkey, change its volume (0–1000%: past 100% the sound is pushed into saturation so it gets louder, and the tile shows its level), reorder it, or remove it.
- **Stop hotkey** sets a global key that stops everything.

Global hotkeys don't fire while an app running as administrator has focus, unless the soundboard is also run as administrator.

Settings and the clip list are saved in `config.json` (next to the code when run from source, or in `%APPDATA%\Soundboard` for the packaged app). Keep it private: it holds your remote key.

## Phone remote

1. Click **ðŸ“± Pair a phone** in the app.
2. On the phone, either scan the QR code with the camera, or open the relay address shown and type the 6-digit code.
3. Tap **Share → Add to Home Screen** for a full-screen button pad.

Tiles turn green while a clip plays. New clips appear on the phone right away. **Unpair all phones** (in the pair window) disconnects every device.

### How it works

```
 phone â”€â”€wssâ”€â”€â–¶  Cloudflare Worker + Durable Object  â—€â”€â”€wssâ”€â”€ PC app
```

The PC and the phone both open outbound WebSockets to a per-PC Durable Object, so nothing on your network has to accept incoming connections. Security works like this:

- The PC holds a secret that only it knows. The first connection claims the device ID, and impostor PCs are refused after that.
- Phones present a key, and the relay stores only its SHA-256 hash.
- Pairing codes are single-use and expire after 10 minutes. Wrong guesses are limited to 10 per address (an IPv6 /64 counts as one) and 50 in total every 10 minutes, so spreading guesses over many addresses doesn't help.

### Running your own relay

The relay lives in [`relay/`](relay/) and uses the [`cf` CLI](https://developers.cloudflare.com/cf/):

```powershell
cd relay
npm install
# edit cloudflare.config.ts: set `domains` to a hostname on your own zone (or remove it to use workers.dev)
cf deploy
```

Then set `"relay_url"` in `config.json` to your relay's URL and restart the app.

## LAN remote (advanced, optional)

Off by default. If it's enabled in **Settings**, the app also serves the same touch page directly on your LAN at `http://<pc-ip>/?k=<key>`. This is useful if your internet goes down. Windows Firewall has to allow Python on your private network.

## Files

- `soundboard.py` contains the app: GUI, audio engine and hotkeys.
- `relay_client.py` connects the app to the relay.
- `relay/` holds the Cloudflare Worker: relay, pairing, and the phone page.
- `remote.py` contains the optional LAN remote.
- `updater.py` checks downloads.ethmai.com for new versions and installs them.
- `tools/make_art.py` draws the app icon and the footer logo images with NumPy.

## License

[MIT](LICENSE). Third-party libraries bundled in the Windows build keep their own licenses.
