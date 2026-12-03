#!/usr/bin/env python3
"""Refresh the NetEase Music numbers on the Music tab.

Run daily by .github/workflows/music-stats.yml. It rewrites the elements
marked data-stat="..." in index.html and zh/index.html:

- followers, songs, first release, latest release: public artist data.
- streams: total plays from the NetEase musician dashboard. This needs a
  logged-in cookie in the NETEASE_COOKIE environment variable (a GitHub
  Actions secret). Without it, streams keep their last value.

Nothing is written unless every page can be updated, so a failure leaves the
site on its last good numbers. The cookie is never printed.
"""
import datetime
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ARTIST_ID = 34179253  # "Frand" on music.163.com
ROOT = Path(__file__).resolve().parent.parent
PAGES = {"en": ROOT / "index.html", "zh": ROOT / "zh" / "index.html"}
CHINA_TZ = datetime.timezone(datetime.timedelta(hours=8))
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"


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


def fetch_public():
    fans = request(f"/api/artist/follow/count/get?id={ARTIST_ID}")["data"]["fansCnt"]
    albums = request(f"/api/artist/albums/{ARTIST_ID}?limit=500")
    songs = albums["artist"]["musicSize"]
    releases = albums["hotAlbums"]
    if not (isinstance(fans, int) and fans > 0 and isinstance(songs, int) and songs > 0 and releases):
        raise ValueError(f"unexpected data: fans={fans!r} songs={songs!r} releases={len(releases)}")

    def date(ms):
        return datetime.datetime.fromtimestamp(ms / 1000, CHINA_TZ).date()

    latest = max(releases, key=lambda a: a["publishTime"])
    first = date(min(a["publishTime"] for a in releases))
    when = date(latest["publishTime"])
    shared = {
        "followers": f"{fans:,}",
        "songs": str(songs),
        "since": str(first.year),
        "latest": latest["name"],
    }
    values = {
        "en": {**shared, "latest-date": f"{MONTHS[when.month - 1]} {when.year}"},
        "zh": {**shared, "latest-date": f"{when.year} 年 {when.month} 月"},
    }
    return values, f"https://music.163.com/album?id={latest['id']}"


def fetch_streams(raw_cookie):
    cookie = raw_cookie.strip()
    if "=" not in cookie:  # just the MUSIC_U value
        cookie = f"MUSIC_U={cookie}"
    body = request("/api/creator/musician/statistic/data/overview/get", cookie + "; os=pc; appver=2.10.13")
    total = (body.get("data") or {}).get("totalPlayCount")
    if body.get("code") != 200 or not isinstance(total, int) or total <= 0:
        raise ValueError(f"dashboard answered code={body.get('code')} message={body.get('message')!r}")
    return total


def fill(text, key, value):
    pattern = re.compile(r'(<(\w+)\b[^>]*\bdata-stat="%s"[^>]*>)(.*?)(</\2>)' % re.escape(key), re.S)
    text, count = pattern.subn(lambda m: m.group(1) + html.escape(value, quote=False) + m.group(4), text)
    if count == 0:
        raise ValueError(f'no element with data-stat="{key}"')
    return text


def set_href(text, key, url):
    tag = re.compile(r'<a\b[^>]*\bdata-stat="%s"[^>]*>' % re.escape(key))
    return tag.sub(lambda m: re.sub(r'href="[^"]*"', f'href="{url}"', m.group(0)), text)


def main():
    status = 0
    try:
        values, latest_url = fetch_public()
    except Exception as exc:  # network error, blocked request, changed API
        print(f"::error::Could not read public NetEase stats, leaving the site unchanged: {exc}")
        return 1

    cookie = os.environ.get("NETEASE_COOKIE", "")
    if cookie.strip():
        try:
            streams = f"{fetch_streams(cookie):,}"
            for lang in values:
                values[lang]["streams"] = streams
        except Exception as exc:
            # Most likely the login expired: keep the old streams number, update the rest,
            # and fail the run so GitHub emails a notice.
            print(f"::error::Could not read streams (has the NetEase login expired?): {exc}")
            status = 1
    else:
        print("::warning::NETEASE_COOKIE is not set, so streams keep their last value.")

    print("NetEase:", values["en"], latest_url)
    # Build both pages first so a problem in one never leaves the other half-updated.
    updated = {}
    for lang, path in PAGES.items():
        before = path.read_text(encoding="utf-8")
        after = before
        for key, value in values[lang].items():
            after = fill(after, key, value)
        after = set_href(after, "latest", latest_url)
        if after != before:
            updated[path] = after
    for path, text in updated.items():
        path.write_text(text, encoding="utf-8")
        print(f"updated {path.relative_to(ROOT)}")
    if not updated:
        print("no change")
    return status


if __name__ == "__main__":
    sys.exit(main())
