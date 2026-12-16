# Teletext football results channel

Every morning this fetches the previous day's English league results
(Premier League, Championship, League One, League Two, National League),
draws them as retro teletext pages (40x24 grid, 8-colour palette, blocky
font), turns them into a video with ffmpeg and uploads it to YouTube. It runs
on GitHub Actions at 07:00 UTC with no one needing to touch it.

Days with no matches are skipped. The description lists every score plus
chapter timestamps for each page.

## How it works

```
GitHub Actions (daily 07:00 UTC)
  -> scorechannel.data     fetch yesterday's results + league tables (ESPN, fallback API-Football)
  -> scorechannel.pages    lay out teletext pages: index, results per league, tables
  -> scorechannel.video    draw frames (Bedstead font), ffmpeg -> 1080p MP4 + thumbnail
  -> scorechannel.youtube  upload with your stored OAuth refresh token
  -> state/uploaded.json   committed back so a day is never posted twice
```

## One-time setup (about 30 minutes)

### 1. YouTube channel
Create the channel on a Google account you will use only for this. Verify it
with a phone number at <https://www.youtube.com/verify> so custom thumbnails
and videos over 15 minutes are allowed.

### 2. Google Cloud project and OAuth client
1. Go to <https://console.cloud.google.com/>, create a project (e.g. "scores-channel").
2. APIs & Services > Library > enable **YouTube Data API v3**.
3. APIs & Services > OAuth consent screen (Google Auth Platform): user type
   **External**, fill the app name and your email, add yourself as a test user.
4. **Publish the app** ("Audience" > "Publish app" / set status to *In production*).
   You do not need to go through Google's verification for your own use; you'll
   just click through an "unverified app" warning when you sign in. This step
   matters: in *Testing* mode the token expires after 7 days and uploads stop.
5. Clients > Create client > **Desktop app**. Download the JSON file.

### 3. Get a refresh token (once)
On your own computer, with Python installed:
```
pip install google-auth-oauthlib
python scripts/get_refresh_token.py client_secret_XXXX.json
```
Sign in with the channel's account and pick the channel. It prints three
values: `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`.

### 4. GitHub repository
Put this folder in a private GitHub repository. Then in the repo:
Settings > Secrets and variables > Actions.

Secrets:
| Name | Value |
|---|---|
| `YT_CLIENT_ID` | from step 3 |
| `YT_CLIENT_SECRET` | from step 3 |
| `YT_REFRESH_TOKEN` | from step 3 |
| `API_FOOTBALL_KEY` | optional, a paid API-Football key used if ESPN fails |

Variables (all optional):
| Name | Default | Meaning |
|---|---|---|
| `CHANNEL_NAME` | `TELESCORES` | name shown in the page header (max 10 chars) |
| `YT_PRIVACY` | `public` | `public`, `unlisted` or `private` |
| `YT_PLAYLIST_ID` | none | add each video to this playlist |
| `LEAGUES` | `PL,CH,L1,L2,NL` | leagues to include |
| `SCORES_PROVIDER` | `espn` | `espn` or `apifootball` |

### 5. Test it
Actions tab > "Daily results video" > Run workflow. Pick a recent match day,
untick "Upload" for a dry run, and download the video from the run's
artifacts. Run it again with upload ticked (set `YT_PRIVACY` to `private`
first if you want to check it on YouTube before going public).

After that it runs itself every day.

## Background music (optional)
Drop royalty-free tracks you have the rights to (`.mp3`, `.m4a`, `.wav`) in
`assets/music/`. One is picked at random each day and looped. With no
tracks the video has a silent audio track.

## Data sources
* **ESPN** (default): free, no key, covers all five leagues. It is an
  unofficial, undocumented endpoint, so it can change without notice.
* **API-Football**: official, about $16/month (Pro). The free plan does not
  cover the current season. Set `API_FOOTBALL_KEY` and it is used
  automatically if ESPN fails, or set `SCORES_PROVIDER=apifootball` to use it
  always.

## Run locally
```
pip install -r requirements.txt     # plus ffmpeg on your PATH
python -m scorechannel --provider sample --date 2026-12-12 --no-upload
python -m scorechannel --date 2026-12-13 --no-upload
```
Output goes to `out/`.

## Font
Bedstead by Ben Harris, public domain (CC0). See `assets/bedstead.otf.license`.
