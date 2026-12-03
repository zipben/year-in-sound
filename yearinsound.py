#!/usr/bin/env python3
"""Year in Sound — a story-style music year-in-review built from your Plex play history.

Talks to Plex only over its HTTP API (URL + token), so it runs anywhere that can reach
your server. Needs Python 3.9+ and ffmpeg (for audio clips). No pip packages.

  python3 yearinsound.py build            # build the site into ./out
  python3 yearinsound.py serve            # build, serve on :8080, rebuild every REFRESH_HOURS
  python3 yearinsound.py users            # list Plex accounts with music plays

Config (env vars or flags):
  PLEX_URL       http://192.168.1.10:32400           (--url)
  PLEX_TOKEN     your X-Plex-Token                     (--token)
  PLEX_USERS     comma-separated account names, "all", or blank for the server owner (--users)
  YEAR           default: current year                 (--year)
  LIBRARIES      comma-separated music library names; blank = all music libraries (--libraries)
  OUT_DIR        default ./out                         (--out)
  PORT           serve port, default 8080              (--port)
  REFRESH_HOURS  serve mode rebuild interval, default 24, 0 = never
  CLIP_SECONDS   default 30;  NO_CLIPS=1 skips audio
  TZ             time zone for "when you listen" stats (e.g. America/New_York)
"""
import argparse, collections, datetime as dt, hashlib, http.server, json, os, re, shutil, ssl, subprocess, sys, threading, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "web", "index.html")
DEFAULT_MS = 220_000


def log(*a):
    print(time.strftime("[%H:%M:%S]"), *a, file=sys.stderr, flush=True)


class Plex:
    def __init__(self, url, token):
        self.url, self.token = url.rstrip("/"), token
        self.ctx = ssl.create_default_context()
        if os.environ.get("PLEX_INSECURE"):
            self.ctx.check_hostname = False; self.ctx.verify_mode = ssl.CERT_NONE

    def full(self, path, **params):
        params["X-Plex-Token"] = self.token
        sep = "&" if "?" in path else "?"
        return f"{self.url}{path}{sep}{urllib.parse.urlencode(params)}"

    def get(self, path, **params):
        req = urllib.request.Request(self.full(path, **params), headers={"Accept": "application/json"})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=60, context=self.ctx) as r:
                    return json.load(r)["MediaContainer"]
            except urllib.error.HTTPError as e:
                if e.code == 401: sys.exit("Plex rejected the token (401). Check PLEX_TOKEN.")
                if attempt == 2: raise
            except Exception:
                if attempt == 2: raise
            time.sleep(1 + attempt)

    def download(self, path, dest, **params):
        with urllib.request.urlopen(self.full(path, **params), timeout=60, context=self.ctx) as r, open(dest, "wb") as f:
            shutil.copyfileobj(r, f)

    def metadata(self, keys):
        out = {}
        keys = [k for k in dict.fromkeys(keys) if k]
        for i in range(0, len(keys), 100):
            for m in self.get("/library/metadata/" + ",".join(keys[i:i + 100])).get("Metadata", []):
                out[m["ratingKey"]] = m
        return out


def slug(*parts):
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:12]


def safe_name(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "user"


def resolve_users(plex, spec):
    accounts = [a for a in plex.get("/accounts").get("Account", []) if a.get("id")]
    by_name = {a["name"].lower(): a for a in accounts if a.get("name")}
    if not spec:
        owner = next((a for a in accounts if a["id"] == 1), accounts[0])
        return [(owner["id"], owner["name"])]
    if spec.strip().lower() == "all":
        return [(a["id"], a["name"]) for a in accounts if a.get("name")]
    out = []
    for name in [s.strip() for s in spec.split(",") if s.strip()]:
        a = by_name.get(name.lower())
        if not a: sys.exit(f"No Plex account named {name!r}. Known: {', '.join(sorted(by_name))}")
        out.append((a["id"], a["name"]))
    return out


def music_sections(plex, names):
    secs = [s for s in plex.get("/library/sections").get("Directory", []) if s["type"] == "artist"]
    if names:
        want = {n.strip().lower() for n in names.split(",") if n.strip()}
        secs = [s for s in secs if s["title"].lower() in want or s["key"] in want]
    return {s["key"] for s in secs}


def fetch_history(plex, account_id, sections):
    rows, start = [], 0
    while True:
        mc = plex.get("/status/sessions/history/all", accountID=account_id, sort="viewedAt:asc",
                      **{"X-Plex-Container-Start": start, "X-Plex-Container-Size": 1000})
        batch = mc.get("Metadata", [])
        rows += [r for r in batch if r.get("type") == "track" and str(r.get("librarySectionID")) in sections]
        start += len(batch)
        if not batch or start >= int(mc.get("totalSize", 0)): break
    return rows


def build_user(plex, cfg, account_id, user_name, out, sections):
    log(f"{user_name}: fetching play history")
    hist = fetch_history(plex, account_id, sections)
    Y = cfg.year
    start, end = dt.datetime(Y, 1, 1).timestamp(), dt.datetime(Y + 1, 1, 1).timestamp()
    year_rows = [h for h in hist if start <= int(h["viewedAt"]) < end]
    if not year_rows:
        log(f"{user_name}: no music plays in {Y}, skipping"); return None
    os.makedirs(f"{out}/img", exist_ok=True); os.makedirs(f"{out}/clips", exist_ok=True)

    log(f"{user_name}: {len(year_rows)} plays in {Y}; fetching track metadata")
    tracks = plex.metadata([h.get("ratingKey") for h in year_rows])
    albums = plex.metadata([t.get("parentRatingKey") for t in tracks.values()])
    artists_meta = plex.metadata([t.get("grandparentRatingKey") for t in tracks.values()])

    def genre_of(t):
        for m in (albums.get(t.get("parentRatingKey")), artists_meta.get(t.get("grandparentRatingKey"))):
            if m and m.get("Genre"): return m["Genre"][0]["tag"]
        return None

    def artist_of(h, t):
        aa = h.get("grandparentTitle") or ""
        credit = (t and t.get("originalTitle")) or aa or "Unknown Artist"
        return (credit if not aa or aa.lower().startswith("various") else aa), credit

    seen_before = {artist_of(h, None)[0].lower() for h in hist if int(h["viewedAt"]) < start}

    plays = []
    for h in year_rows:
        t = tracks.get(h.get("ratingKey"))
        artist, credit = artist_of(h, t)
        plays.append(dict(artist=artist, credit=credit, album_artist=h.get("grandparentTitle") or artist,
                          album=h.get("parentTitle") or "", title=h.get("title") or "",
                          ms=(t and t.get("duration")) or DEFAULT_MS,
                          when=dt.datetime.fromtimestamp(int(h["viewedAt"])), t=t))

    def mins(ms): return int(round(ms / 60000))

    by_artist = collections.defaultdict(lambda: dict(ms=0, n=0, songs=collections.Counter(), t=None))
    by_song = collections.defaultdict(lambda: dict(ms=0, n=0))
    by_album = collections.defaultdict(lambda: dict(ms=0, n=0, songs=collections.Counter()))
    by_month = collections.defaultdict(lambda: dict(ms=0, n=0, artists=collections.Counter(), songs=collections.Counter()))
    by_day = collections.defaultdict(lambda: dict(ms=0, n=0, artists=collections.Counter(), songs=collections.Counter()))
    hour_songs = collections.defaultdict(collections.Counter)
    genre_songs = collections.defaultdict(collections.Counter)
    by_hour, by_weekday, genre_ms = collections.Counter(), collections.Counter(), collections.Counter()
    song_meta = {}
    for p in plays:
        sk = (p["artist"], p["title"])
        a = by_artist[p["artist"]]; a["ms"] += p["ms"]; a["n"] += 1; a["songs"][sk] += 1
        if p["t"] and a["t"] is None: a["t"] = p["t"]
        s = by_song[sk]; s["ms"] += p["ms"]; s["n"] += 1
        if sk not in song_meta or (p["t"] and not song_meta[sk]["t"]): song_meta[sk] = p
        al = by_album[(p["album_artist"], p["album"])]; al["ms"] += p["ms"]; al["n"] += 1; al["songs"][sk] += 1
        m = by_month[p["when"].month]; m["ms"] += p["ms"]; m["n"] += 1; m["artists"][p["artist"]] += p["ms"]; m["songs"][sk] += 1
        d = by_day[p["when"].date()]; d["ms"] += p["ms"]; d["n"] += 1; d["artists"][p["artist"]] += 1; d["songs"][sk] += 1
        by_hour[p["when"].hour] += p["ms"]; hour_songs[p["when"].hour][sk] += 1; by_weekday[p["when"].weekday()] += p["ms"]
        g = p["t"] and genre_of(p["t"])
        if g: genre_ms[g] += p["ms"]; genre_songs[g][sk] += 1
    total_ms = sum(p["ms"] for p in plays)

    # ---- media ----
    img_cache, clip_cache = {}, {}

    def fetch_img(key):
        if not key: return None
        if key in img_cache: return img_cache[key]
        rel = f"img/{slug(key)}.jpg"; path = f"{out}/{rel}"
        if not os.path.exists(path):
            try:
                plex.download("/photo/:/transcode", path, width=800, height=800, minSize=1, upscale=1,
                              url=f"/library/metadata/{key}/thumb")
            except Exception as e:
                log("  image failed", key, e)
                if os.path.exists(path): os.remove(path)
        img_cache[key] = rel if os.path.exists(path) else None
        return img_cache[key]

    def make_clip(t):
        if not t or cfg.no_clips: return None
        rk = t["ratingKey"]
        if rk in clip_cache: return clip_cache[rk]
        rel = f"clips/{slug(rk)}.mp3"; path = f"{out}/{rel}"
        if not os.path.exists(path):
            try: part = t["Media"][0]["Part"][0]["key"]
            except (KeyError, IndexError): clip_cache[rk] = None; return None
            L = cfg.clip_seconds
            dur = (t.get("duration") or DEFAULT_MS) / 1000
            ss = max(0, min(dur * 0.33, dur - L - 2))
            fo = max(0, min(L, dur) - 3)
            cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{ss:.1f}", "-t", str(L), "-i", plex.full(part),
                   "-vn", "-ac", "2", "-ar", "44100", "-b:a", "160k",
                   "-af", f"afade=t=in:d=1.5,afade=t=out:st={fo}:d=3", path + ".tmp.mp3"]
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode == 0: os.replace(path + ".tmp.mp3", path)
            else: log("  clip failed", t.get("title"), r.stderr.replace(plex.token, "***")[:200])
        clip_cache[rk] = rel if os.path.exists(path) else None
        return clip_cache[rk]

    def song_obj(sk, clip=True):
        p = song_meta[sk]; t = p["t"]; s = by_song[sk]
        return dict(title=p["title"], artist=p["credit"], album=p["album"], plays=s["n"], minutes=mins(s["ms"]),
                    cover=fetch_img(t and t.get("parentRatingKey")), clip=make_clip(t) if clip else None)

    def artist_obj(name, clip=True):
        a = by_artist[name]; t = a["t"]
        return dict(name=name, plays=a["n"], minutes=mins(a["ms"]), songs=len(a["songs"]),
                    image=fetch_img(t and t.get("grandparentRatingKey")),
                    top_song=song_obj(a["songs"].most_common(1)[0][0], clip))

    def album_obj(ak, clip=True):
        al = by_album[ak]; top = al["songs"].most_common(1)[0][0]; t = song_meta[top]["t"]
        return dict(title=ak[1], artist=ak[0], plays=al["n"], minutes=mins(al["ms"]),
                    year=t and t.get("parentYear"), cover=fetch_img(t and t.get("parentRatingKey")),
                    top_song=song_obj(top, clip))

    top_artists = sorted(by_artist, key=lambda k: -by_artist[k]["ms"])
    top_songs = sorted(by_song, key=lambda k: (-by_song[k]["n"], -by_song[k]["ms"]))
    top_albums = sorted(by_album, key=lambda k: -by_album[k]["ms"])
    new_all = [a for a in top_artists if a.lower() not in seen_before]
    new_artists = [a for a in top_artists[5:] if a.lower() not in seen_before]

    days = sorted(by_day)
    best = cur = 1; best_end = days[0]
    for i in range(1, len(days)):
        cur = cur + 1 if (days[i] - days[i - 1]).days == 1 else 1
        if cur > best: best, best_end = cur, days[i]
    big_day = max(by_day, key=lambda d: by_day[d]["ms"]); bd = by_day[big_day]

    def crossings(fn, steps):
        res, acc, si = [], 0, 0
        for p in plays:
            if not fn(p): continue
            acc += p["ms"]
            while si < len(steps) and acc >= steps[si] * 60000:
                res.append(dict(minutes=steps[si], date=str(p["when"].date()), song=p["title"], artist=p["credit"], sk=(p["artist"], p["title"]))); si += 1
        return res
    ta = top_artists[0]
    milestones = crossings(lambda p: True, [s for s in (1000, 5000, 10000, 25000, 50000, 75000, 100000, 150000) if s * 60000 <= total_ms])
    artist_milestones = crossings(lambda p: p["artist"] == ta, [s for s in (100, 500, 1000, 2500, 5000, 10000) if s * 60000 <= by_artist[ta]["ms"]])

    peak_hour = max(range(24), key=lambda h: by_hour[h])
    night = sum(by_hour[h] for h in (22, 23, 0, 1, 2, 3, 4)) / total_ms
    morning = sum(by_hour[h] for h in range(5, 10)) / total_ms
    persona = "Night Owl" if night > .25 else "Early Bird" if morning > .25 else "Daytime Devotee" if 9 <= peak_hour <= 17 else "Evening Listener"

    months = []
    for mo in range(1, 13):
        m = by_month.get(mo)
        if not m: months.append(dict(month=mo, minutes=0)); continue
        top_a = m["artists"].most_common(1)[0][0]
        top_s = max((k for k in m["songs"] if k[0] == top_a), key=lambda k: m["songs"][k])
        months.append(dict(month=mo, minutes=mins(m["ms"]), plays=m["n"], artist=top_a,
                           artist_image=artist_obj(top_a, False)["image"], song=song_obj(top_s)))

    log(f"{user_name}: rendering media")
    for m in milestones + artist_milestones:
        m["track"] = song_obj(m.pop("sk"))
    data = dict(
        user=user_name, year=Y, generated=dt.datetime.now().isoformat(timespec="minutes"),
        history_start=str(dt.datetime.fromtimestamp(int(hist[0]["viewedAt"])).date()),
        through=str(max(p["when"] for p in plays).date()),
        minutes=mins(total_ms), plays=len(plays), songs=len(by_song), artists=len(by_artist), albums=len(by_album),
        days_listened=len(by_day),
        top_artists=[artist_obj(a) for a in top_artists[:10]],
        top_songs=[song_obj(s) for s in top_songs[:10]],
        top_albums=[album_obj(a) for a in top_albums[:10]],
        genres=[dict(name=g, minutes=mins(ms), pct=round(100 * ms / sum(genre_ms.values()), 1), song=song_obj(genre_songs[g].most_common(1)[0][0], i == 0)) for i, (g, ms) in enumerate(genre_ms.most_common(6))],
        months=months, top_month=max(months, key=lambda m: m["minutes"])["month"],
        hours=[mins(by_hour[h]) for h in range(24)], peak_hour=peak_hour, peak_song=song_obj(hour_songs[peak_hour].most_common(1)[0][0]), persona=persona,
        top_weekday=["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"][max(range(7), key=lambda d: by_weekday[d])],
        streak=dict(days=best, start=str(best_end - dt.timedelta(days=best - 1)), end=str(best_end)),
        big_day=dict(date=str(big_day), minutes=mins(bd["ms"]), plays=bd["n"], artist=bd["artists"].most_common(1)[0][0],
                     song=song_obj(max((k for k in bd["songs"] if k[0] == bd["artists"].most_common(1)[0][0]), key=lambda k: bd["songs"][k]))),
        new_artists=dict(count=len(new_all), top=[artist_obj(a) for a in new_artists[:5]]),
        milestones=milestones, artist_milestones=artist_milestones,
    )
    with open(f"{out}/data.json.tmp", "w") as f: json.dump(data, f, indent=1, default=str)
    os.replace(f"{out}/data.json.tmp", f"{out}/data.json")
    shutil.copy(TEMPLATE, f"{out}/index.html")
    # drop media no longer referenced
    used = set(re.findall(r'"((?:img|clips)/[^"]+)"', open(f"{out}/data.json").read()))
    for sub in ("img", "clips"):
        for fn in os.listdir(f"{out}/{sub}"):
            if f"{sub}/{fn}" not in used: os.remove(f"{out}/{sub}/{fn}")
    log(f"{user_name}: done — {data['plays']} plays, {data['minutes']} min, top artist {ta}")
    return data


CHOOSER = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Year in Sound</title><style>
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#07070b;color:#fff;
font-family:-apple-system,BlinkMacSystemFont,Inter,system-ui,sans-serif}
main{width:min(420px,100%);padding:24px}h1{font-size:44px;letter-spacing:-.04em;margin:0 0 6px}
p{color:rgba(255,255,255,.6);margin:0 0 24px}a{display:flex;justify-content:space-between;padding:16px 18px;margin-bottom:10px;border-radius:14px;
background:rgba(255,255,255,.08);color:#fff;text-decoration:none;font-weight:700}a span{color:rgba(255,255,255,.55);font-weight:500}
</style></head><body><main><h1>{year}</h1><p>Pick a listener</p>{links}</main></body></html>"""


def build_all(cfg):
    plex = Plex(cfg.url, cfg.token)
    sections = music_sections(plex, cfg.libraries)
    if not sections: sys.exit("No music libraries found on this server (or none matched LIBRARIES).")
    users = resolve_users(plex, cfg.users)
    os.makedirs(cfg.out, exist_ok=True)
    if len(users) == 1:
        build_user(plex, cfg, *users[0], cfg.out, sections)
        return
    built = []
    for uid, name in users:
        d = build_user(plex, cfg, uid, name, os.path.join(cfg.out, safe_name(name)), sections)
        if d: built.append((name, d))
    links = "".join(f'<a href="{safe_name(n)}/">{n}<span>{d["minutes"]:,} min</span></a>'
                    for n, d in sorted(built, key=lambda x: -x[1]["minutes"]))
    with open(os.path.join(cfg.out, "index.html"), "w") as f:
        f.write(CHOOSER.replace("{year}", str(cfg.year)).replace("{links}", links or "<p>No music plays found.</p>"))


def serve(cfg):
    def loop():
        while True:
            try: build_all(cfg)
            except SystemExit as e: log("build failed:", e)
            except Exception as e: log("build failed:", repr(e))
            if cfg.refresh_hours <= 0: return
            time.sleep(cfg.refresh_hours * 3600)
    os.makedirs(cfg.out, exist_ok=True)
    if not os.path.exists(os.path.join(cfg.out, "index.html")):
        with open(os.path.join(cfg.out, "index.html"), "w") as f:
            f.write('<meta http-equiv="refresh" content="10"><body style="background:#000;color:#fff;font:20px system-ui;padding:40px">Building your year in sound… this page refreshes automatically.')
    threading.Thread(target=loop, daemon=True).start()
    handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=cfg.out, **k)
    http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
    log(f"serving {cfg.out} on http://0.0.0.0:{cfg.port}")
    http.server.ThreadingHTTPServer(("", cfg.port), handler).serve_forever()


def main():
    env = os.environ.get
    ap = argparse.ArgumentParser(description="Year in Sound: a music year-in-review from Plex play history")
    ap.add_argument("command", nargs="?", default="build", choices=["build", "serve", "users"])
    ap.add_argument("--url", default=env("PLEX_URL", "http://127.0.0.1:32400"))
    ap.add_argument("--token", default=env("PLEX_TOKEN"))
    ap.add_argument("--users", default=env("PLEX_USERS", ""))
    ap.add_argument("--year", type=int, default=int(env("YEAR") or dt.date.today().year))
    ap.add_argument("--libraries", default=env("LIBRARIES", ""))
    ap.add_argument("--out", default=env("OUT_DIR", os.path.join(os.getcwd(), "out")))
    ap.add_argument("--port", type=int, default=int(env("PORT", "8080")))
    ap.add_argument("--refresh-hours", type=float, default=float(env("REFRESH_HOURS", "24")))
    ap.add_argument("--clip-seconds", type=int, default=int(env("CLIP_SECONDS", "30")))
    ap.add_argument("--no-clips", action="store_true", default=bool(env("NO_CLIPS")))
    cfg = ap.parse_args()
    if not cfg.token: sys.exit("Set PLEX_TOKEN (or --token). See README for how to find it.")
    if not cfg.no_clips and not shutil.which("ffmpeg"):
        log("ffmpeg not found — building without audio clips"); cfg.no_clips = True
    if cfg.command == "users":
        plex = Plex(cfg.url, cfg.token); secs = music_sections(plex, cfg.libraries)
        for uid, name in resolve_users(plex, "all"):
            n = len(fetch_history(plex, uid, secs))
            if n: print(f"{name:30} {n:>7} music plays (all time)")
    elif cfg.command == "serve":
        serve(cfg)
    else:
        build_all(cfg)


if __name__ == "__main__":
    main()
