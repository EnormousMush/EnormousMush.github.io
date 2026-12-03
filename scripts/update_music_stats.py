#!/usr/bin/env python3
"""Refresh music.json, the data the Music tab is drawn from.

.github/workflows/music-stats.yml runs this every day just after midnight
Beijing time with --snapshot, and without it on pushes and manual runs.

music.json holds:
  streams   total plays, from the NetEase musician dashboard. Needs a logged-in
            cookie in NETEASE_COOKIE (a GitHub Actions secret); otherwise the
            last value is kept.
  likes     all-time likes (red hearts), including songs that went offline.
            Not wired up yet: it stays null and the page hides it.
  top       the three most-liked songs that are online now
  latest    the newest release
  daily     one entry per Beijing day: streams and likes gained that day
  snapshot  the totals the next daily entry is measured against

Daily likes come from the public per-song like counts. Offline songs can't
gain likes, so the songs that are online cover every new like.

If the public data can't be read, nothing is written and the script exits 1.
If only the dashboard fails (usually an expired login), everything else still
updates and the script exits 1 so GitHub sends a notice. The cookie is never
printed.
"""
import argparse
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
# A daily entry is only recorded when the previous snapshot is about a day old,
# so a late or skipped scheduled run leaves a gap instead of a wrong number.
MIN_GAP, MAX_GAP = datetime.timedelta(hours=20), datetime.timedelta(hours=28)


def request(path, cookie=None):
    headers = {"User-Agent": UA, "Referer": "https://music.163.com/"}
    data = None
    if cookie:  # dashboard endpoints want a form POST with the login cookie
        headers["Cookie"] = cookie
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = urllib.parse.urlencode({}).encode()
    req = urllib.request.Request("https://music.163.com" + path, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def cover(url):
    # NetEase answers with a random image server (p1, p2, ...); pin one so the file
    # only changes when the cover itself does.
    if not url:
        return None
    return re.sub(r"^https?://p\d+\.music\.126\.net/", "https://p1.music.126.net/", url) + "?param=112y112"


def fetch_public():
    """Online songs with their like counts, and the newest release."""
    artist = request(f"/api/v1/artist/{ARTIST_ID}")
    songs = artist["hotSongs"]
    if not songs:
        raise ValueError("no songs returned")

    def likes(song_id):
        body = request(f"/api/song/red/count?songId={song_id}")
        count = body["data"]["count"]
        if not isinstance(count, int):
            raise ValueError(f"bad like count for {song_id}: {body}")
        return count

    with ThreadPoolExecutor(4) as pool:
        counts = list(pool.map(likes, [s["id"] for s in songs]))
    song_likes = {str(s["id"]): c for s, c in zip(songs, counts)}

    ranked = sorted(zip(songs, counts), key=lambda pair: -pair[1])[:3]
    top = [
        {"id": s["id"], "name": s["name"], "likes": c, "cover": cover(s["al"].get("picUrl"))}
        for s, c in ranked
    ]

    albums = request(f"/api/artist/albums/{ARTIST_ID}?limit=500")["hotAlbums"]
    if not albums:
        raise ValueError("no releases returned")
    newest = max(albums, key=lambda a: a["publishTime"])
    released = datetime.datetime.fromtimestamp(newest["publishTime"] / 1000, BEIJING).date()
    latest = {
        "id": newest["id"],
        "name": newest["name"],
        "date": released.isoformat(),
        "cover": cover(newest.get("picUrl")),
    }
    return song_likes, top, latest


def fetch_streams(raw_cookie):
    cookie = raw_cookie.strip()
    if "=" not in cookie:  # just the MUSIC_U value
        cookie = f"MUSIC_U={cookie}"
    body = request("/api/creator/musician/statistic/data/overview/get", cookie + "; os=pc; appver=2.10.13")
    total = (body.get("data") or {}).get("totalPlayCount")
    if body.get("code") != 200 or not isinstance(total, int) or total <= 0:
        raise ValueError(f"dashboard answered code={body.get('code')} message={body.get('message')!r}")
    return total


def take_snapshot(data, now, streams_now, song_likes):
    """Turn the gap since the last snapshot into one daily entry, then re-snapshot."""
    snap = data.get("snapshot")
    if snap:
        age = now - datetime.datetime.fromisoformat(snap["at"])
        if age < MIN_GAP:
            print(f"last snapshot is only {age} old, keeping it")
            return
        if age <= MAX_GAP:
            day = (now.astimezone(BEIJING) - datetime.timedelta(hours=12)).date().isoformat()
            before = snap.get("songLikes") or {}
            common = [sid for sid in song_likes if sid in before]
            entry = {
                "date": day,
                "streams": streams_now - snap["streams"] if streams_now is not None and snap.get("streams") is not None else None,
                "likes": sum(song_likes[sid] - before[sid] for sid in common) if common else None,
            }
            daily = [d for d in data.get("daily", []) if d["date"] != day] + [entry]
            data["daily"] = sorted(daily, key=lambda d: d["date"])[-KEEP_DAYS:]
            print("daily entry:", entry)
        else:
            print(f"last snapshot is {age} old, starting a fresh one")
    data["snapshot"] = {
        "at": now.isoformat(timespec="seconds"),
        "streams": streams_now,
        "songLikes": song_likes,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", action="store_true", help="record the daily snapshot (scheduled run)")
    args = parser.parse_args()

    data = json.loads(DATA.read_text(encoding="utf-8")) if DATA.exists() else {}
    before = json.dumps(data, sort_keys=True)
    status = 0

    try:
        song_likes, top, latest = fetch_public()
    except Exception as exc:  # network error, blocked request, changed API
        print(f"::error::Could not read public NetEase data, leaving music.json unchanged: {exc}")
        return 1

    fresh_streams = None
    cookie = os.environ.get("NETEASE_COOKIE", "")
    if cookie.strip():
        try:
            fresh_streams = fetch_streams(cookie)
        except Exception as exc:
            print(f"::error::Could not read streams (has the NetEase login expired?): {exc}")
            status = 1
    else:
        print("::warning::NETEASE_COOKIE is not set, so streams keep their last value.")

    if fresh_streams is not None:
        data["streams"] = fresh_streams
    data.setdefault("streams", None)
    data.setdefault("likes", None)
    data["top"] = top
    data["latest"] = latest
    data.setdefault("daily", [])
    if args.snapshot:
        take_snapshot(data, datetime.datetime.now(datetime.timezone.utc), fresh_streams, song_likes)

    print("streams:", data["streams"], "| top:", [t["name"] for t in top], "| latest:", latest["name"])
    if json.dumps(data, sort_keys=True) != before:
        DATA.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print("updated music.json")
    else:
        print("no change")
    return status


if __name__ == "__main__":
    sys.exit(main())
