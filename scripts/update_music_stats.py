#!/usr/bin/env python3
"""Refresh music.json, the data the Music tab is drawn from.

.github/workflows/music-stats.yml runs this several times a day, because GitHub
can start a scheduled run many hours late. NetEase publishes each day's numbers
at 9:00 Beijing time the next morning; the first run after that records them,
and later scheduled runs that day stop without contacting NetEase.

music.json holds:
  streams  all-time plays                       (dashboard)
  likes    all-time likes, offline songs included (dashboard, "collect")
  top      the three most-played songs, each with all-time streams (dashboard)
           and likes (public)
  charted  songs that made a NetEase chart        (dashboard)
  latest   the newest release (public; keeps its last value when NetEase
           refuses the album list)
  daily    one entry per Beijing day: plays and likes NetEase reports for
           that day (dashboard). Days the job missed get their plays from
           NetEase's play history; likes have no history, so they stay null.

The dashboard needs a logged-in cookie in NETEASE_COOKIE (a GitHub Actions
secret). Without it, or if it has expired, only the public parts update, the
rest keep their last values, and an expired login exits 1 so GitHub sends a
notice. The cookie is never printed, and earnings fields are never read.
"""
import datetime
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ARTIST_ID = 34179253  # "Frand" on music.163.com
DATA = Path(__file__).resolve().parent.parent / "music.json"
BEIJING = datetime.timezone(datetime.timedelta(hours=8))
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
KEEP_DAYS = 400
REFRESH_HOUR = 9  # Beijing hour when NetEase publishes the previous day


def request(path, cookie=None, form=None):
    headers = {"User-Agent": UA, "Referer": "https://music.163.com/"}
    data = None
    if cookie:  # dashboard endpoints want a form POST with the login cookie
        headers["Cookie"] = cookie
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = urllib.parse.urlencode(form or {}).encode()
    req = urllib.request.Request("https://music.163.com" + path, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def dashboard(path, cookie, form=None):
    body = request(path, cookie, form)
    if body.get("code") != 200 or not isinstance(body.get("data"), dict):
        raise ValueError(f"{path} answered code={body.get('code')} message={body.get('message')!r}")
    return body["data"]


def cover(url):
    # NetEase answers with a random image server (p1, p2, ...); pin one so the file
    # only changes when the cover itself does.
    if not url:
        return None
    return re.sub(r"^https?://p\d+\.music\.126\.net/", "https://p1.music.126.net/", url) + "?param=112y112"


def public_list(path, key):
    body = request(path)
    if not body.get(key):
        raise ValueError(f"{path} answered code={body.get('code')} message={body.get('message')!r}")
    return body[key]


def fetch_songs():
    return public_list(f"/api/v1/artist/{ARTIST_ID}", "hotSongs")


def fetch_latest():
    albums = public_list(f"/api/artist/albums/{ARTIST_ID}?limit=500", "hotAlbums")
    newest = max(albums, key=lambda a: a["publishTime"])
    released = datetime.datetime.fromtimestamp(newest["publishTime"] / 1000, BEIJING).date()
    return {
        "id": newest["id"],
        "name": newest["name"],
        "date": released.isoformat(),
        "cover": cover(newest.get("picUrl")),
    }


def public_likes(song_id):
    count = request(f"/api/song/red/count?songId={song_id}")["data"]["count"]
    if not isinstance(count, int):
        raise ValueError(f"bad like count for {song_id}")
    return count


def fetch_dashboard(cookie, songs):
    """All-time totals, yesterday's numbers, and the three most-played songs."""
    total = dashboard("/api/nmusician/statistics/songs/total", cookie)
    yesterday = dashboard("/api/nmusician/statistics/songs/daily", cookie).get("indexs")

    def plays(song):
        data = dashboard(
            "/api/nmusician/production/song/statistics/get",
            cookie,
            {"songId": song["id"], "artistId": ARTIST_ID},
        )
        return data.get("playCount") or 0, (data.get("boardInfo") or "").strip()

    with ThreadPoolExecutor(4) as pool:
        stats = list(pool.map(plays, songs))
    counts = [count for count, _ in stats]
    # Songs that made a NetEase chart, e.g. boardInfo "飙升榜1次".
    charted = [
        {"id": s["id"], "name": s["name"], "board": board, "cover": cover(s["al"].get("picUrl"))}
        for s, (count, board) in sorted(zip(songs, stats), key=lambda pair: -pair[1][0])
        if board
    ]
    ranked = sorted(zip(songs, counts), key=lambda pair: -pair[1])[:3]
    top = [
        {
            "id": s["id"],
            "name": s["name"],
            "streams": c,
            "likes": public_likes(s["id"]),
            "cover": cover(s["al"].get("picUrl")),
        }
        for s, c in ranked
    ]

    streams, likes = total.get("play"), total.get("collect")
    if not (isinstance(streams, int) and streams > 0 and isinstance(likes, int) and likes > 0):
        raise ValueError("dashboard totals look wrong")
    return {
        "streams": streams,
        "likes": likes,
        "top": top,
        "charted": charted,
        # None when NetEase has not published the day yet.
        "yesterday": yesterday and {"streams": yesterday.get("play"), "likes": yesterday.get("collect")},
    }


def fill_missed_days(daily, last, cookie):
    """Add plays for days between the first entry and `last` that were never recorded."""
    have = {d["date"] for d in daily}
    first = min(have, default=last)
    span = (datetime.date.fromisoformat(last) - datetime.date.fromisoformat(first)).days + 1
    if len([d for d in have if d <= last]) >= span:
        return daily
    path = "/api/creator/musician/play/count/statistic/data/trend/get"
    history = request(path, cookie, {"startTime": first, "endTime": last})
    if history.get("code") != 200 or not isinstance(history.get("data"), list):
        raise ValueError(f"{path} answered code={history.get('code')} message={history.get('message')!r}")
    missed = [
        {"date": h["dateTime"], "streams": int(h["dataValue"]), "likes": None}
        for h in history["data"]
        if first <= h["dateTime"] <= last and h["dateTime"] not in have
    ]
    print("filled from play history:", [d["date"] for d in missed])
    return sorted(daily + missed, key=lambda d: d["date"])


def main():
    data = json.loads(DATA.read_text(encoding="utf-8")) if DATA.exists() else {}
    before = json.dumps(data, sort_keys=True)
    status = 0

    now = datetime.datetime.now(BEIJING)
    published = now.hour >= REFRESH_HOUR
    day = (now - datetime.timedelta(hours=REFRESH_HOUR, days=1)).date().isoformat()
    recorded = any(d["date"] == day and d["likes"] is not None for d in data.get("daily", []))
    if recorded and os.environ.get("GITHUB_EVENT_NAME") == "schedule":
        print(f"{day} is already recorded, nothing to do")
        return 0

    try:
        songs = fetch_songs()
    except Exception as exc:  # network error, blocked request, changed API
        print(f"::error::Could not read public NetEase data, leaving music.json unchanged: {exc}")
        return 1
    try:
        data["latest"] = fetch_latest()
    except Exception as exc:  # only the release date needs this list, so carry on
        print(f"::warning::Could not read the release list, keeping the last one: {exc}")
        # Album ids grow over time, so a higher one is a release we cannot date.
        newest = max((s["al"] for s in songs), key=lambda al: al["id"])
        if newest["id"] > data.get("latest", {}).get("id", 0):
            print(f"::error::New release {newest['name']!r} (album {newest['id']}): "
                  "set \"latest\" in music.json by hand, NetEase is refusing the release list.")
            status = 1

    raw = os.environ.get("NETEASE_COOKIE", "").strip()
    if raw:
        cookie = (raw if "=" in raw else f"MUSIC_U={raw}") + "; os=pc; appver=2.10.13"
        try:
            dash = fetch_dashboard(cookie, songs)
            data["streams"], data["likes"], data["top"] = dash["streams"], dash["likes"], dash["top"]
            data["charted"] = dash["charted"]
            if not (published and dash["yesterday"]):
                print(f"::warning::NetEase has not published the numbers for a new day yet ({now:%H:%M} in Beijing).")
            else:
                entry = {"date": day, **dash["yesterday"]}
                daily = [d for d in data.get("daily", []) if d["date"] != day] + [entry]
                data["daily"] = sorted(daily, key=lambda d: d["date"])[-KEEP_DAYS:]
                print("daily entry:", entry)
                try:
                    data["daily"] = fill_missed_days(data["daily"], day, cookie)[-KEEP_DAYS:]
                except Exception as exc:
                    print(f"::warning::Could not fill in missed days: {exc}")
        except Exception as exc:
            print(f"::error::Could not read the musician dashboard (has the NetEase login expired?): {exc}")
            status = 1
    else:
        print("::warning::NETEASE_COOKIE is not set, so dashboard numbers keep their last values.")

    data.pop("snapshot", None)
    data.setdefault("daily", [])
    print("streams:", data.get("streams"), "| likes:", data.get("likes"),
          "| top:", [t["name"] for t in data.get("top", [])], "| latest:", data.get("latest", {}).get("name"))
    if json.dumps(data, sort_keys=True) != before:
        DATA.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print("updated music.json")
    else:
        print("no change")
    return status


if __name__ == "__main__":
    sys.exit(main())
