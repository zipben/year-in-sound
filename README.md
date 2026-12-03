# Year in Sound

A story-style music year in review, built from your Plex play history. Tap through full-screen slides showing your top artists, songs and albums, total minutes, genres, month-by-month favorites, listening habits, milestones and new discoveries. Each slide plays a 30-second clip of the song it's about.

![Year in Sound slides](docs/hero.jpg)

<table>
<tr>
<td><img src="docs/screenshots/03-top-artist.jpg" width="200"><br><sub>Top artist</sub></td>
<td><img src="docs/screenshots/05-top-albums.jpg" width="200"><br><sub>Top albums</sub></td>
<td><img src="docs/screenshots/06-monthly-number-ones.jpg" width="200"><br><sub>Each month's #1 (tap to hear)</sub></td>
<td><img src="docs/screenshots/08-discoveries.jpg" width="200"><br><sub>New discoveries</sub></td>
</tr>
</table>

It talks to Plex only through its HTTP API, so it works with any Plex Media Server (Linux, Windows, macOS, NAS or Docker) that the machine running it can reach. All you need is the server's URL and a Plex token.

## Quick start (Docker)

```sh
git clone https://github.com/zipben/year-in-sound.git && cd year-in-sound
echo "PLEX_TOKEN=your-token-here" > .env
# edit docker-compose.yml: set PLEX_URL to your server's LAN address, and TZ
docker compose up -d --build
```

Open `http://<docker-host>:8080`. The first build takes anywhere from a few seconds to a few minutes, depending on how much you listen. The page refreshes itself when the build finishes. It rebuilds every `REFRESH_HOURS` so the stats stay current through December.

## Without Docker

You need Python 3.9 or later and `ffmpeg` on your PATH. No pip packages are required.

```sh
export PLEX_URL=http://192.168.1.10:32400 PLEX_TOKEN=your-token-here
python3 yearinsound.py users      # who has music plays on this server
python3 yearinsound.py build      # writes the site to ./out
python3 yearinsound.py serve      # build + serve on :8080 (+ periodic rebuild)
```

`./out` is a plain static site, so you can also host it with any web server. The browser needs `http(s)://` to load the data, so opening `index.html` as a local file won't work.

## Finding your Plex token

In Plex Web, open any item, click **⋯ → Get Info → View XML**. The URL that opens ends in `X-Plex-Token=…`. That value is your token. (Plex's support article "Finding an authentication token / X-Plex-Token" covers other ways.) Use the **server owner's** token so that every account's history is visible.

## Settings

| Env var | Flag | Default | |
|---|---|---|---|
| `PLEX_URL` | `--url` | `http://127.0.0.1:32400` | Plex server address |
| `PLEX_TOKEN` | `--token` | — | required |
| `PLEX_USERS` | `--users` | server owner | `all` builds a page per listener, with a picker page in front; or list names: `alice,bob` |
| `YEAR` | `--year` | current year | |
| `LIBRARIES` | `--libraries` | all music libraries | comma-separated library names |
| `OUT_DIR` | `--out` | `./out` (`/data` in Docker) | |
| `PORT` | `--port` | `8080` | serve mode |
| `REFRESH_HOURS` | `--refresh-hours` | `24` | serve mode; `0` = build once |
| `CLIP_SECONDS` | `--clip-seconds` | `30` | |
| `NO_CLIPS` | `--no-clips` | off | skip audio clips (no ffmpeg needed) |
| `TZ` | | system | time zone for the hour-of-day stats |
| `PLEX_INSECURE` | | off | skip TLS verification for `https://` Plex URLs with self-signed certificates |

## Controls

Tap the right side (or press →) to go forward, and the left side (or ←) to go back. You can also swipe. Hold or press Space to pause the music. Tapping a row in the top-songs list, or a tile on the month grid, plays that song's clip. Add `#s=5` to the URL to jump straight to a slide.

Slides don't advance on their own. To make them advance on a timer, set `const AUTO = true` in `web/index.html`.

## How the stats are counted

- **Plays** are Plex's own play history, the same data behind "Recently Played". Plex logs a track as played once you finish it, or skip it near the end.
- **Minutes** are each played track's full length, added up.
- **Artists:** a track counts toward its album artist. "Feat." and "&" collaborations go to the main artist. On Various Artists compilations, the track artist gets the credit.
- **Genre** is the album's first genre tag, or the artist's if the album has none.
- **New artists** are artists with no plays before this year. This only goes back as far as your server's play history, so on a newer server the count will be high.
- **Clips** are cut from about one-third of the way into each track, with short fades at both ends.

## Privacy

The site has no login, and it shows a listening history along with clips of your music. Keep it on your LAN or VPN (Tailscale works well) rather than exposing it to the internet. The Plex token is never written into the site. Only `data.json`, cover images and clips are.

## License

MIT
