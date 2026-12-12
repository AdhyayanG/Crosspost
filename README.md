<img src="assets/crosspost.png" width="96" alt="CrossPost logo">

# CrossPost

Post one video to your own YouTube channel, Instagram (as a Reel) and Facebook Page (as a Reel), then get the three links back. Windows desktop app, official APIs only, one user, your own accounts.

## Install

Windows: download `CrossPost-Setup-<version>.exe` from the Releases page. To build it yourself: `installer.bat` (needs Inno Setup, `winget install JRSoftware.InnoSetup`). Pushing a tag like `v1.0.0` makes GitHub Actions build and attach it.

An AI agent setting this up for you should read [AGENTS.md](AGENTS.md).

## Run it

Needs Python 3.12 and, optionally, FFmpeg (`winget install Gyan.FFmpeg`). Without FFmpeg everything still works, but the video checks and "Make it fit everywhere" are switched off and the app says so.

```
run.bat --demo
```

`run.bat` creates `.venv`, installs `requirements.txt` on first run, then starts the app in its own window (Edge app mode, falling back to your default browser). Demo mode needs no keys: accounts look connected, uploads are simulated, links are fake, and a banner reads "Demo mode: nothing is posted". You can also toggle demo mode on the Accounts screen. Run `run.bat` without `--demo` for the real thing.

Tests: `python -m pytest -q` (all HTTP is mocked; FFmpeg is used for the probe tests).

Make a standalone app: `build.bat` produces `dist\CrossPost\CrossPost.exe` (PyInstaller one-folder, no console window).

Options: `--demo`, `--port N`, `--no-window`, `--version`.

### Demo test hook

In demo mode, put the text `demo-fail` in a platform's title, caption or description and that platform fails on its first attempt, then succeeds on Retry. Otherwise about 12% of demo uploads fail on the first try (`CROSSPOST_DEMO_FAIL=0` turns it off, `CROSSPOST_DEMO_SPEED=3` makes it faster).

## Adding real keys

Everything below is also shown inside the app on the Accounts screen.

### Google (YouTube)

1. In Google Cloud Console create a project and enable **YouTube Data API v3**.
2. OAuth consent screen: user type External, add yourself as a **Test user**.
3. Create credentials, **OAuth client ID**, type **Desktop app**. Copy the client ID and client secret.
4. In CrossPost: Accounts, YouTube, paste both, Connect. Your browser opens, you approve `youtube.upload` and `youtube.readonly`.

Notes: while the consent screen is in Testing mode Google expires the refresh token after 7 days, so CrossPost will ask you to reconnect weekly (publish the app to avoid this; for personal use you can leave it unverified). Uploads from an unverified API project may be locked as private until the project passes Google's audit; if your videos arrive private, that is why. Each upload costs 1,600 quota units of the default 10,000 per day, so about six uploads a day.

### Meta (Instagram + Facebook)

1. At developers.facebook.com create an app (type Business or Other). Add **Facebook Login for Business** (or Facebook Login).
2. Valid OAuth redirect URI: `http://localhost:8765/api/meta/callback`
3. Permissions: `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `instagram_basic`, `instagram_content_publish`, `business_management`.
4. Your Instagram account must be **Creator or Business** and linked to your Facebook Page.
5. In CrossPost: Accounts, Meta, paste App ID and App Secret, Connect, pick the Page. If OAuth gives you trouble there is a "paste a token" fallback.

While the app is in **Development mode** you do not need App Review, and it works for roles on the app (you). Posts made this way may be invisible to other people until the app is Live, so check a test post from another account. If Facebook refuses with a permission error, your Page may need **Page Publishing Authorization**.

## Platform limits (checked in the compose screen)

| | YouTube | Instagram Reel | Facebook Reel |
|---|---|---|---|
| Length | any (Short if 3 min or less and square/vertical) | 3 s to 15 min | 3 to 90 s |
| Shape | any | 9:16 best | 9:16 best |
| Size | 256 GB | 300 MB | not checked by the app |
| Text | title 100, description 5,000 | caption 2,200, 30 hashtags, 20 mentions | description 63,000 |

A video over 90 s still goes to Facebook, as a normal Page video instead of a Reel, and the app tells you. Meta limits API-published Reels to about 30 per 24 hours per Page.

## Where things live

- Secrets (Google client secret and tokens, Meta app secret, Page token): Windows Credential Manager via `keyring`, one entry per secret, long values split into chunks under the 2.5 KB limit. Never in plain files or logs (a log filter redacts anything token-shaped).
- Settings (no secrets): `%APPDATA%\CrossPost\settings.json`. History database: `%APPDATA%\CrossPost\history.db`.
- Uploaded media: `%LOCALAPPDATA%\CrossPost\media`, deleted after 7 days (`retention_days` in settings.json).

## Security

Listens on 127.0.0.1:8765 only. A random session token is injected into the page and required in a header on every API call. Host headers other than 127.0.0.1 or localhost are rejected. No CORS. Strict CSP, no inline scripts or styles. No browser automation and no unofficial APIs anywhere.

## Defaults I chose

- Graph API version `v26.0` (setting `graph_version`).
- Port 8765; if another CrossPost is already running, the new one just opens a window on it.
- Window: Edge `--app` mode; closes the server about 3 minutes after the window goes away, but never while a post is still running.
- Shared caption pre-fills each tab until you edit that tab yourself; hashtags and mentions are counted per platform.
- YouTube privacy defaults to public, "not made for kids"; the category defaults to Gaming (change it in the YouTube tab).
- Instagram uses the Page token first, with one retry on the user token if Meta rejects it.
- Upload retries: YouTube chunks 8 MB with exponential backoff; Meta resumes from `bytes_transfered`, max 3 tries; processing polled every 5 s, 10 min timeout.
- Retry re-runs only the platform that failed. For Reels it first checks what the failed attempt already did, so it does not post twice. A demo post always stays a demo post.
- "Make it fit everywhere": H.264 + AAC 48 kHz, 1080x1920, 30 fps max, MP4, faststart, letterboxed rather than cropped.
- Dark theme only, one accent (crimson).
- History keeps every post until you remove it.

## Docs check (December 2026)

Checked against the current Google and Meta developer docs:

- Instagram Reels: container `POST /{ig-id}/media` with `upload_type=resumable`, upload to `rupload.facebook.com/ig-api-upload/...`, `media_publish`, status via `status_code`. Unchanged.
- Facebook Reels: `POST /{page-id}/video_reels` with `upload_phase` start, upload to the returned `rupload` URL, finish with `video_state=PUBLISHED`. Unchanged. Docs now show `v25.0` and `v26.0` in examples; v26.0 is the default here.
- YouTube: `videos.insert` resumable upload and scopes unchanged.
- One thing I could not confirm from the docs: the host for the over-90 s Page video fallback (`graph-video.facebook.com`). It is covered by mocked tests but not tried against Meta. If it fails, change `_publish_video` in `crosspost/platforms/facebook.py`.

## Not tested

Built and tested on Linux. Windows-only pieces (Credential Manager backend, Edge app window, `.bat` files, PyInstaller build) were written carefully but not run. No real API call has ever been made, since no keys existed.

## Troubleshooting

- **YouTube asks to reconnect every week:** the 7-day Testing-mode expiry above.
- **"Instagram account not found":** it must be Creator or Business and linked to the selected Page.
- **Permission error on Facebook:** check Page Publishing Authorization, and that you chose a Page you can create content on.
- **Posted but nobody sees it (Meta):** the app is in Development mode; check from another account or go Live.
- **Port in use:** `run.bat --port 8800` (then add that redirect URI in Meta as well).
- **Checks are greyed out:** FFmpeg and ffprobe are not on PATH.

Fonts: Geist and Geist Mono (SIL OFL). Icons: Phosphor (MIT). Licenses are in `crosspost/static`.
