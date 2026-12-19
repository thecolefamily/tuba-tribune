"""Finds the newest Tiny Desk videos on NPR Music's YouTube channel and saves them to tinydesk.json.
Runs every 20 minutes in GitHub Actions. Uses only Python's standard library."""
import json, re, sys, urllib.request
from xml.etree import ElementTree as ET

FEED = "https://www.youtube.com/feeds/videos.xml?channel_id=UC4eYXhJI4-7wSWc8UNRwD4A"  # NPR Music
OUT = "tinydesk.json"
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
      "media": "http://search.yahoo.com/mrss/"}


def main():
    try:
        req = urllib.request.Request(FEED, headers={"User-Agent": "Mozilla/5.0 (TubaTribune)"})
        root = ET.fromstring(urllib.request.urlopen(req, timeout=30).read())
    except Exception as e:
        print(f"feed failed: {e}", file=sys.stderr)
        return
    videos = []
    for entry in root.findall("a:entry", NS):
        title = (entry.findtext("a:title", "", NS) or "").strip()
        vid = entry.findtext("yt:videoId", "", NS)
        if not vid or not re.search(r"tiny desk", title, re.I) or re.search(r"#shorts?\b|trailer|teaser", title, re.I):
            continue
        videos.append({"id": vid, "title": title, "published": entry.findtext("a:published", "", NS),
                       "url": f"https://www.youtube.com/watch?v={vid}"})
    # Full concerts first if the newest few include clips or contest promos
    videos.sort(key=lambda v: v["published"], reverse=True)
    if not videos:
        print("no Tiny Desk videos in the feed right now; keeping the last ones")
        return
    try:
        old = json.load(open(OUT))
    except Exception:
        old = {}
    if old.get("videos") and old["videos"][0]["id"] == videos[0]["id"] and len(old["videos"]) == len(videos[:6]):
        print("no new Tiny Desk")
        return
    json.dump({"videos": videos[:6]}, open(OUT, "w"), indent=1, ensure_ascii=False)
    print("newest:", videos[0]["title"])


if __name__ == "__main__":
    main()
