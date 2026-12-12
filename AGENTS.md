# CrossPost: guide for an AI agent

You are helping a person install and use CrossPost on their own Windows PC. CrossPost posts one video to their own YouTube channel, Instagram (Reel) and Facebook Page (Reel) with the official APIs, and returns the three links. It is a single-user, local app. Nothing leaves the machine except calls to Google and Meta.

Read this whole file before acting. Do the steps in order and stop when something needs the person (marked **PERSON**).

## 0. Rules you must follow

- Never ask the person to paste a secret (client secret, app secret, token) into chat. They type secrets into the CrossPost Accounts screen only. CrossPost stores them in Windows Credential Manager.
- Never write secrets to files, logs, commits or the README. `.env` files are not used.
- Do not use browser automation, scraping or unofficial libraries (instagrapi etc.) to post. Official APIs only.
- Do not edit `crosspost/platforms/*` to "work around" an API error. Read the error text in the app; it names the fix (see section 7).
- Always try demo mode first. It needs no keys and proves the install works.

## 1. Install (pick one)

**A. Installer (easiest).** Download `CrossPost-Setup-<version>.exe` from the repository's Releases page and run it. It installs per user (no admin needed) and offers a "demo mode" Start menu shortcut. Skip to section 2.

**B. From source.** Needs Python 3.12 (python.org or `winget install Python.Python.3.12`).

```
git clone <repo-url> CrossPost
cd CrossPost
run.bat --demo
```

`run.bat` creates `.venv`, installs `requirements.txt` once, then starts the app.

**Optional, recommended: FFmpeg** (for video checks and "Make it fit everywhere"):

```
winget install Gyan.FFmpeg
```

Open a new terminal afterwards so `ffmpeg` and `ffprobe` are on PATH. Verify: `ffprobe -version`. Without it the app still posts, but fit checks are off.

**Build the installer yourself** (Windows): `winget install JRSoftware.InnoSetup`, then `installer.bat`. Output: `installer\Output\CrossPost-Setup-<version>.exe`. The GitHub Action `build-installer` does the same on a version tag (`git tag v1.0.0 && git push --tags`) and attaches the installer to the release.

## 2. Smoke test in demo mode

Start with `run.bat --demo` (or the "CrossPost (demo mode)" shortcut, or the toggle on the Accounts screen). A window opens at `http://127.0.0.1:8765` with the banner "Demo mode: nothing is posted". Drop in any short video, give YouTube a title, press Publish, and confirm three fake links appear and the History screen lists the post. To see a failure and Retry, put `demo-fail` in a platform's title or caption.

## 3. Collect the real keys (**PERSON**)

The person needs two sets of credentials. Walk them through each step; they do the clicking and typing.

### 3a. Google (YouTube)

1. https://console.cloud.google.com : create a project, enable **YouTube Data API v3**.
2. OAuth consent screen: User type External. Add their own Google account under **Test users**.
3. Credentials, Create credentials, **OAuth client ID**, application type **Desktop app**.
4. Keep the **Client ID** and **Client secret** ready.

Value to enter in CrossPost: Client ID + Client secret. Scopes requested: `youtube.upload`, `youtube.readonly`.

### 3b. Meta (Instagram + Facebook)

Prerequisites: a Facebook **Page** they manage; an Instagram account switched to **Creator or Business** and linked to that Page.

1. https://developers.facebook.com : create an app (Business type). Add the **Facebook Login for Business** (or Facebook Login) product.
2. Valid OAuth Redirect URI: `http://localhost:8765/api/meta/callback` (if you changed the port, use that port).
3. Permissions needed: `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `instagram_basic`, `instagram_content_publish`, `business_management`.
4. Add their own Facebook account as an app role (Admin/Developer/Tester). Development mode is fine for personal use and needs no App Review.
5. Keep the **App ID** and **App Secret** (App settings, Basic) ready.

## 4. Where the keys go

All of it is entered in the running app, **Accounts** screen (plug icon in the top bar). Turn demo mode off first.

| Field | Screen section | Stored in |
|---|---|---|
| Google Client ID + Client secret | YouTube | secret in Credential Manager, ID in settings |
| (after Connect) Google OAuth tokens | YouTube | Credential Manager |
| Meta App ID | Meta | `%APPDATA%\CrossPost\settings.json` |
| Meta App secret | Meta | Credential Manager |
| (after Connect) user token + Page token | Meta | Credential Manager |

Connect flow:

1. YouTube: paste both values, press **Connect**. A browser opens; sign in with the test-user account and approve. If Google shows "app not verified", choose Advanced, continue. The channel name then appears in the status.
2. Meta: paste App ID and App secret, press **Connect**, approve in the browser, then pick the Facebook Page in the picker. The linked Instagram account is detected from the Page. If OAuth is troublesome, use the **paste a token** fallback with a long-lived Page access token.

Both rows must show Connected before the first real post.

## 5. First real post

1. Turn demo mode off (banner disappears).
2. Drop a vertical (9:16) video, 3 to 90 seconds, under 300 MB. Fill the shared caption; it fills all three tabs.
3. Fix anything red. Amber is a warning, not a blocker. "Make it fit everywhere" re-encodes with FFmpeg.
4. Press **Publish to N platforms** (or Ctrl+Enter). Each platform shows live progress. Use **Retry** on a failed row only.
5. Use **Copy all** to copy the links. History keeps them.

Start with a private/unlisted YouTube privacy setting if they are nervous about a first test.

## 6. Where things live

- Settings (no secrets): `%APPDATA%\CrossPost\settings.json`. History: `%APPDATA%\CrossPost\history.db`.
- Uploaded video copies: `%LOCALAPPDATA%\CrossPost\media`, auto-deleted after 7 days (`retention_days` in settings.json).
- Secrets: Windows Credential Manager, entries named `CrossPost...`, one per secret.
- Uninstalling keeps all of the above. To wipe: delete both folders and the CrossPost credentials.

## 7. Troubleshooting (map error to fix)

| Symptom | Cause and fix |
|---|---|
| YouTube asks to reconnect after about a week | Google consent screen is in Testing mode: refresh tokens expire after 7 days. Press Connect again, or publish the consent screen. |
| YouTube video is private after upload | Unverified API project; Google locks uploads private until audit. Change privacy in YouTube Studio. |
| YouTube "quota exceeded" | Default 10,000 units/day, an upload costs 1,600. Wait until the quota resets (midnight Pacific). |
| Instagram "account not found" | Instagram must be Creator/Business and linked to the selected Facebook Page. |
| Facebook permission error | Page Publishing Authorization may be required; confirm the person has a role that can create content on the Page. |
| Posts work but others cannot see them (Meta) | App is in Development mode. Check from another account, or switch the app Live. |
| Video over 90 s | Facebook posts it as a normal Page video, not a Reel (the app says so). |
| Port 8765 busy | `run.bat --port 8800`, and add that redirect URI in Meta. |
| Fit checks greyed out | FFmpeg/ffprobe not on PATH. Install and reopen the terminal. |
| `Host` or 403 errors when scripting | The API needs the per-run session token header and a 127.0.0.1/localhost Host. Use the UI, not curl. |

## 8. Working on the code

```
python -m pytest -q        # all HTTP is mocked; FFmpeg needed for probe tests
```

Layout: `crosspost/{server,config,vault,media,jobs,history,demo}.py`, `crosspost/platforms/{youtube,instagram,facebook,meta}.py`, `crosspost/static/` (plain HTML/CSS/JS, no build step), `tests/`. Each platform exposes `connect / status / disconnect / publish(video_path, details, progress_callback) -> {url, id}` with an injectable HTTP session and sleep, which is how tests mock everything. Keep the Graph API version in the `graph_version` setting (default `v26.0`).

Known unverified item: the over-90 s Facebook fallback posts to `graph-video.facebook.com`; confirm against Meta's docs if it fails (`_publish_video` in `platforms/facebook.py`).

CrossPost was built and tested on Linux; the Windows-only parts (Credential Manager, Edge app window, `.bat` files, PyInstaller, Inno Setup) have not been run on a real Windows machine yet. If one of them fails, report the exact error rather than guessing.
