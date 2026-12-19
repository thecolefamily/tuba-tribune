"""The Tuba Tribune updater.

Runs on a schedule in GitHub Actions and saves everything to data.json for the page:
  * Denver and Rutherford-area headlines from Google News, with paywalled sites,
    opinion pieces and repeats of the same story removed
  * Things to do this week, from Denverite's free weekend guide
  * Concerts in the next week from Ticketmaster (only if a TICKETMASTER_KEY secret is set)
  * The latest Costco deal roundups from Costco Insider
Uses only Python's standard library.
"""
import html, json, os, re, sys, time, urllib.parse, urllib.request
from datetime import timedelta
from html.parser import HTMLParser
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET

OUT = "data.json"

# Sites that need a subscription (or meter you out quickly). Never shown.
PAYWALLED = [
    "denverpost.com", "denvergazette.com", "coloradopolitics.com", "bizjournals.com",
    "businessden.com", "dailycamera.com", "coloradoan.com", "gazette.com", "northjersey.com", "app.com", "nytimes.com", "wsj.com", "washingtonpost.com",
    "bloomberg.com", "theathletic.com", "ft.com", "economist.com", "newyorker.com",
    "theatlantic.com", "businessinsider.com", "barrons.com", "latimes.com", "bostonglobe.com",
    "njbiz.com", "newsday.com", "nypost.com", "foxnews.com", "msn.com", "yahoo.com",
]

# Free, reliable outlets. These win when two outlets cover the same story.
DENVER_PREFERRED = [
    "denverite.com", "cpr.org", "coloradosun.com", "9news.com", "denver7.com",
    "kdvr.com", "cbsnews.com", "axios.com", "westword.com", "rockymountainpbs.org",
    "kunc.org", "coloradonewsline.com", "5280.com", "denverlibrary.org",
]
NJ_PREFERRED = [
    "patch.com", "tapinto.net", "nj.com", "njspotlightnews.org", "newjerseymonitor.com",
    "nj1015.com", "news12.com", "pix11.com", "abc7ny.com", "nbcnewyork.com",
    "gothamist.com", "insidernj.com", "cbsnews.com", "jerseydigs.com", "hudsonreporter.com",
]

OPINION = re.compile(r"^(opinion|op-ed|editorial|letters?|column|guest (column|commentary)|commentary|"
                     r"letter to the editor|perspective|my view|your view)\b|\|\s*opinion|\bopinion\s*[:|]",
                     re.I)

# Rutherford is also a county in Tennessee and North Carolina and a common surname.
NOT_NJ = re.compile(r"rutherford county|rutherford college|murfreesboro|smyrna|tenn\b|tennessee|"
                    r"\bn\.?c\.?\b|north carolina|forest city|spindale|rutherfordton|hayes|"
                    r"kelly rutherford|rutherford falls|lyndhurst,? ohio|ohio|cleveland", re.I)
NJ_TERMS = re.compile(r"new jersey|\bn\.?j\.?\b|bergen|meadowlands|metlife|east rutherford|rutherford,? n|rutherford police|rutherford schools|"
                      r"lyndhurst|carlstadt|north arlington|nutley|hackensack|passaic|paterson|newark|"
                      r"jersey city|hoboken|teaneck|paramus|secaucus|clifton|american dream|garden state|"
                      r"wallington|wood-ridge|kearny|belleville", re.I)

FEEDS = {
    "denver": [
        ('Denver (site:denverite.com OR site:cpr.org OR site:coloradosun.com OR site:9news.com OR '
         'site:denver7.com OR site:kdvr.com OR site:axios.com OR site:westword.com OR site:cbsnews.com) when:2d', 3),
        ("Denver when:1d", 2),
        ("Denver Colorado news when:2d", 3),
    ],
    "rutherford": [
        ('"Rutherford" NJ when:7d', 7),
        ('"East Rutherford" OR Lyndhurst NJ OR Carlstadt OR "North Arlington" OR Nutley when:5d', 5),
        ('"Bergen County" when:2d', 3),
    ],
}
COUNTS = {"denver": 8, "rutherford": 5}
MAX_PER_SOURCE = 2

STOP = set("""a an the and or but of to in on at for from by with as is are was were be been it its this that
these those after before over under into about new says say said will would could can may might just more
than not no up out off his her their our your they them he she we you who what when where why how amid
during near says report reports news update updates live video watch""".split())


UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) TubaTribune/1.0 (family newspaper)"}


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return r.read()


def fetch(query):
    return get("https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"}))


def domain_of(url):
    host = urllib.parse.urlparse(url or "").netloc.lower()
    return host[4:] if host.startswith("www.") else host


def matches(domain, lst):
    return any(domain == d or domain.endswith("." + d) or d in domain for d in lst)


def clean_title(title, source):
    t = (title or "").strip()
    if source and t.endswith(" - " + source):
        t = t[: -len(source) - 3]
    else:
        t = re.sub(r"\s+[-|–]\s+[^-|–]{2,60}$", "", t)
    return t.strip()


# Words nearly every local headline shares; they say nothing about which story it is.
PLACE = set("""denver colorado metro area front range nj jersey bergen county city town state local
rutherford east residents officials police""".split())


def tokens(title):
    """Rough 'fingerprint' of a headline: key words, trimmed to 4 letters so snow/snowstorm and
    park/parks match."""
    words = re.findall(r"[a-z0-9']+", title.lower())
    out = set()
    for w in words:
        w = w.strip("'")
        if w in STOP or w in PLACE:
            continue
        if w.isdigit() or len(w) > 2:
            out.add(w[:4])
    return out


def same_story(a, b):
    """True when two headlines are very likely the same story."""
    if not a or not b:
        return False
    inter = len(a & b)
    jaccard = inter / len(a | b)
    overlap = inter / min(len(a), len(b))
    return jaccard >= 0.4 or (overlap >= 0.6 and inter >= 3)


def parse(xml_bytes, max_days):
    items = []
    root = ET.fromstring(xml_bytes)
    now = datetime.now(timezone.utc)
    for it in root.iter("item"):
        src = it.find("source")
        source = (src.text or "").strip() if src is not None else ""
        src_url = src.get("url", "") if src is not None else ""
        title = clean_title(it.findtext("title"), source)
        try:
            pub = parsedate_to_datetime(it.findtext("pubDate"))
        except Exception:
            pub = now
        if (now - pub).total_seconds() > max_days * 86400:
            continue
        items.append({
            "title": title,
            "link": it.findtext("link") or "",
            "source": source,
            "domain": domain_of(src_url),
            "published": pub.astimezone(timezone.utc).isoformat(),
        })
    return items


def keep(item, section):
    if not item["title"] or len(item["title"]) < 20:
        return False
    if matches(item["domain"], PAYWALLED):
        return False
    if OPINION.search(item["title"]):
        return False
    if section == "rutherford":
        t = item["title"]
        if NOT_NJ.search(t):
            return False
        if not (NJ_TERMS.search(t) or matches(item["domain"], NJ_PREFERRED)):
            return False
    return True


def build(section, seen_tokens):
    preferred = DENVER_PREFERRED if section == "denver" else NJ_PREFERRED
    pool = []
    for query, days in FEEDS[section]:
        try:
            pool += parse(fetch(query), days)
        except Exception as e:  # one feed failing shouldn't stop the others
            print(f"  feed failed ({query[:40]}...): {e}", file=sys.stderr)
        time.sleep(1)
    pool = [i for i in pool if keep(i, section)]
    # Preferred free outlets first, then newest first, so the version we keep is the best one.
    pool.sort(key=lambda i: i["published"], reverse=True)
    pool.sort(key=lambda i: 0 if matches(i["domain"], preferred) else 1)

    chosen, per_source = [], {}
    for item in pool:
        tk = tokens(item["title"])
        if any(same_story(tk, s) for s in seen_tokens):
            continue
        key = item["domain"] or item["source"]
        if per_source.get(key, 0) >= MAX_PER_SOURCE:
            continue
        seen_tokens.append(tk)
        per_source[key] = per_source.get(key, 0) + 1
        chosen.append(item)
        if len(chosen) >= COUNTS[section]:
            break
    chosen.sort(key=lambda i: i["published"], reverse=True)
    return chosen


# ---------------------------------------------------------------- Things to do

WANT = [  # (pattern, points): what Frank and Jenna like most
    (r"jazz|brass|funk|soul|blues|second line|big band|live music|concert|band\b|orchestra|symphony|bluegrass", 4),
    (r"market|craft|makers|maker|artisan|flea|bazaar|fair\b|farmers", 4),
    (r"lights?\b|light show|drone|lantern|illuminat|glow", 3),
    (r"class|workshop|lesson|meetup|social|mixer|trivia|game night|board game|club\b|community|volunteer|dance", 3),
    (r"comedy|theater|theatre|show|improv|ballet|circus|magic", 2),
    (r"festival|fest\b|parade|celebration|party", 2),
    (r"brewery|beer|wine|tasting|food", 1),
]
SKIP_CATEGORY = re.compile(r"kids and family", re.I)
CATEGORIES = re.compile(r"^(just for fun|kids and family|comedy and theater|art, culture,? and media|eat and drink|"
                        r"music and nightlife|sports and fitness|worth the trip|holiday|markets?)\.?$", re.I)
DAYNAME = re.compile(r"^(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b[^a-z]*([a-z]{3})?", re.I)
PRICEISH = re.compile(r"\$|free|no cover|prices vary|cover|donation|tickets", re.I)
TIMEISH = re.compile(r"\d\s*(a\.m|p\.m)|noon|midnight|times vary|all day|dusk", re.I)


ABBREV = re.compile(r"(\b[A-Z]|\b(St|Ave|Blvd|Pkwy|Dr|Rd|Mt|Ft|Jr|Sr|No|Ste|Hwy|Pl|Ln|Ct|Cir|Dept|Univ|vs|a\.m|p\.m))$")


def split_sentences(text):
    """Splits an event line on '. ' but not after abbreviations like 'St.' or 'W.'."""
    pieces, out = re.split(r"\.\s+", text), []
    for piece in pieces:
        if out and ABBREV.search(out[-1]) and not re.match(r"\d|\$|free|no cover", piece, re.I) or (out and out[-1].endswith(("a.m", "p.m")) and re.match(r"[a-z]", piece)):
            out[-1] += ". " + piece
        else:
            out.append(piece)
    return [x.strip() for x in out if x.strip()]


class GuideParser(HTMLParser):
    """Collects headings and paragraphs (with their first link) from an article page."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks, self.tag, self.buf, self.href = [], None, [], None

    def handle_starttag(self, tag, attrs):
        if tag in ("h2", "h3", "h4", "p", "li"):
            self.tag, self.buf, self.href = tag, [], None
        elif tag == "a" and self.tag and self.href is None:
            self.href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if tag == self.tag:
            text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
            if text:
                self.blocks.append((tag, text, self.href))
            self.tag = None

    def handle_data(self, data):
        if self.tag:
            self.buf.append(data)


def find_guide():
    """Newest Denverite 'Things to do in Denver this weekend' article from the last 8 days.
    Returns (title, link, published date, article HTML or None)."""
    now = datetime.now(timezone.utc)
    pat = re.compile(r"things to do in denver this weekend|things to do in denver", re.I)
    # 1) Denverite's site search API (returns the article text directly)
    try:
        api = ("https://denverite.com/wp-json/wp/v2/posts?per_page=10&orderby=date&_fields=title,link,date_gmt,content&search="
               + urllib.parse.quote("things to do in denver this weekend"))
        for post in json.loads(get(api)):
            title = html.unescape(re.sub(r"<[^>]+>", "", post.get("title", {}).get("rendered", ""))).strip()
            if not pat.search(title):
                continue
            pub = datetime.fromisoformat(post["date_gmt"]).replace(tzinfo=timezone.utc)
            if now - pub < timedelta(days=8):
                print(f"  guide found via site search: {title}")
                return title, post.get("link"), pub, post.get("content", {}).get("rendered")
    except Exception as e:
        print(f"  guide search failed: {e}", file=sys.stderr)
    # 2) Denverite's RSS feeds
    for url in ["https://denverite.com/?s=things+to+do+in+denver+this+weekend&feed=rss2",
                "https://denverite.com/feed/", "https://denverite.com/category/things-to-do/feed/"]:
        try:
            root = ET.fromstring(get(url))
        except Exception as e:
            print(f"  guide feed failed ({url}): {e}", file=sys.stderr)
            continue
        for it in root.iter("item"):
            title = html.unescape((it.findtext("title") or "").strip())
            if not pat.search(title):
                continue
            try:
                pub = parsedate_to_datetime(it.findtext("pubDate"))
            except Exception:
                continue
            if now - pub < timedelta(days=8):
                print(f"  guide found via feed: {title}")
                body = it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
                return title, it.findtext("link"), pub, body
    return None, None, None, None


def build_guides():
    """Backup: this week's 'things to do' roundups from free local outlets (headlines and links)."""
    pool = []
    for q in ('"things to do" Denver weekend when:7d', '"things to do in Denver" when:7d', 'Denver events this weekend when:5d'):
        try:
            pool += parse(fetch(q), 8)
        except Exception as e:
            print(f"  guides feed failed: {e}", file=sys.stderr)
        time.sleep(1)
    pool = [i for i in pool if not matches(i["domain"], PAYWALLED) and len(i["title"]) > 20]
    pool.sort(key=lambda i: i["published"], reverse=True)
    out, seen = [], []
    for i in pool:
        tk = tokens(i["title"])
        if any(same_story(tk, x) for x in seen):
            continue
        seen.append(tk)
        out.append(i)
        if len(out) == 6:
            break
    return out


def build_events():
    title, link, pub, body = find_guide()
    if not link:
        print("  no Denverite weekend guide found in the last 8 days")
        return {}
    days3 = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

    def date_for(day):
        """The calendar date of the first weekday named `day` on or after the guide came out."""
        if day not in days3:
            return ""
        start = (pub - timedelta(hours=7)).date() - timedelta(days=1)
        for k in range(8):
            d = start + timedelta(days=k)
            if d.weekday() == days3.index(day):
                return d.isoformat()
        return ""
    try:
        p = GuideParser()
        p.feed(body if body else get(link).decode("utf-8", "replace"))
    except Exception as e:
        print(f"  guide page failed: {e}", file=sys.stderr)
        return {"title": title, "link": link, "items": []}
    day, cat, found = "", "", {}
    for tag, text, href in p.blocks:
        if tag in ("h2", "h3", "h4") or len(text) < 40:
            m = DAYNAME.match(text)
            if m and len(text) < 30:
                day = text.split(",")[0][:3]
                continue
            if CATEGORIES.match(text.strip()):
                cat = text.strip().rstrip(".")
                continue
            if tag != "p":
                continue
        parts = split_sentences(text)
        if len(parts) < 3 or not PRICEISH.search(parts[-1]) or len(parts[0]) > 90:
            continue
        name, price = parts[0].rstrip("."), parts[-1].rstrip(".")
        time_part = next((x for x in parts[1:-1] if TIMEISH.search(x)), "")
        venue = parts[1] if parts[1] != time_part else ""
        if SKIP_CATEGORY.search(cat):
            continue
        blob = f"{name} {venue} {cat}"
        score = sum(pts for pat, pts in WANT if re.search(pat, blob, re.I))
        if re.search(r"music and nightlife", cat, re.I):
            score += 2
        free = bool(re.search(r"free|no cover", price, re.I)) and "$" not in price
        key = re.sub(r"\W+", "", name.lower())
        if key in found:
            if day and day not in found[key]["days"]:
                found[key]["days"].append(day)
            continue
        if time_part.endswith(("a.m", "p.m")):
            time_part += "."
        if ABBREV.search(venue):
            venue += "."
        found[key] = {"name": name, "venue": venue, "time": time_part, "days": [day] if day else [],
                      "price": price[:60], "free": free, "link": href or link, "cat": cat, "score": score}
    items = sorted(found.values(), key=lambda e: -e["score"])
    for e in items:
        d = e.pop("days")
        e["day"] = d[0] if len(d) == 1 else (f"{d[0]}–{d[-1]}" if d else "")
        e["date"] = date_for(d[0]) if d else ""
    return {"title": title, "link": link, "items": items[:24]}


# ---------------------------------------------------------------- Concerts (optional)

FAVORITES = ["soul rebels", "rebirth", "dirty dozen", "youngblood", "lake street dive", "bela fleck", "béla fleck",
             "flecktones", "sammy rae", "stevie wonder", "trombone shorty", "galactic", "preservation hall",
             "tuba skinny", "hot 8", "snarky puppy", "vulfpeck", "lettuce", "the motet", "big gigantic",
             "tame impala", "twiddle", "lucky chops", "glen david andrews", "jon batiste", "anderson paak",
             "jacob collier", "cory wong", "greta van fleet", "lemon twigs", "herbie hancock"]
GOOD_GENRES = re.compile(r"jazz|blues|r&b|funk|soul|world|reggae|latin|folk|classical|gospel", re.I)


def load_artist_names():
    """Reads the artist list from content.js so artists he'd like get top billing."""
    try:
        js = open("content.js", encoding="utf-8").read()
        block = js[js.index("TRIB.artists"):js.index("TRIB.books")]
        return [n.lower() for n in re.findall(r'\["([^"]+)","', block)]
    except Exception:
        return []


def build_concerts():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    data = tm_get({"latlong": "39.7392,-104.9903", "radius": "35", "unit": "miles",
                   "classificationName": "music", "size": "100", "sort": "date,asc",
                   "startDateTime": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "endDateTime": (now + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")})
    if not data:
        return []
    liked = set(FAVORITES + load_artist_names() + [norm(b) for b in load_favorites()])
    shows, seen = [], set()
    for ev in data.get("_embedded", {}).get("events", []):
        name = ev.get("name", "")
        cls = (ev.get("classifications") or [{}])[0]
        genre = (cls.get("genre") or {}).get("name", "")
        sub = (cls.get("subGenre") or {}).get("name", "")
        if genre == "Country" or (genre == "Pop" and sub in ("Pop", "Undefined", "")):
            continue  # he isn't into mainstream pop or country
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        show = tm_show(ev)
        try:
            show["day"] = datetime.strptime(show["date"], "%Y-%m-%d").strftime("%a, %b %-d")
        except Exception:
            show["day"] = show["date"]
        show["genre"] = genre if genre not in ("Undefined", "Other") else ""
        show["score"] = (10 if any(a in norm(name) for a in liked) else 0) + (3 if GOOD_GENRES.search(f"{genre} {sub}") else 0)
        shows.append(show)
    shows.sort(key=lambda s: (-s["score"], s["date"]))
    return shows[:8]


def tm_get(params):
    key = os.environ.get("TICKETMASTER_KEY", "").strip()
    if not key:
        return None
    try:
        time.sleep(0.3)  # stay well under Ticketmaster's 5-requests-per-second limit
        return json.loads(get("https://app.ticketmaster.com/discovery/v2/events.json?" +
                              urllib.parse.urlencode({"apikey": key, **params})))
    except Exception as e:
        print(f"  ticketmaster failed ({params.get('keyword', '')}): {e}", file=sys.stderr)
        return {}


def tm_show(ev):
    pr = (ev.get("priceRanges") or [{}])[0]
    price = ""
    if pr.get("min"):
        price = f"${pr['min']:.0f}" + (f"–${pr['max']:.0f}" if pr.get("max") and pr["max"] > pr["min"] else "")
    st = ev.get("dates", {}).get("start", {})
    venue = ((ev.get("_embedded") or {}).get("venues") or [{}])[0]
    city = (venue.get("city") or {}).get("name", "")
    return {"name": ev.get("name", ""), "date": st.get("localDate", ""), "time": (st.get("localTime") or "")[:5],
            "venue": venue.get("name", ""), "city": city, "price": price, "url": ev.get("url", "")}


def load_favorites():
    try:
        js = open("content.js", encoding="utf-8").read()
        block = js[js.index("TRIB.favoriteBands"):]
        block = block[block.index("["):block.index("];") + 1]
        return re.findall(r'"([^"]+)"', block)
    except Exception:
        return [n.title() for n in FAVORITES]


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower().replace("é", "e").replace("&", "and")).strip()


def build_alerts(redrocks):
    """Favorite bands playing anywhere in Colorado in the next year."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    alerts, seen = [], set()
    favs = load_favorites()
    for band in favs:
        data = tm_get({"keyword": band, "stateCode": "CO", "classificationName": "music", "size": "10", "sort": "date,asc",
                       "startDateTime": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "endDateTime": (now + timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ")})
        if data is None:
            break  # no key
        for ev in (data.get("_embedded") or {}).get("events", []):
            if norm(band) not in norm(ev.get("name", "")):
                continue
            show = tm_show(ev)
            k = (norm(band), show["date"])
            if k not in seen:
                seen.add(k)
                alerts.append({**show, "band": band})
    # Red Rocks shows don't always sell through Ticketmaster, so check the venue's own calendar too
    for show in redrocks:
        hits = [b for b in favs if norm(b) in norm(show["name"] + " " + show.get("support", ""))]
        if hits and not any((norm(b), show["date"]) in seen for b in hits):
            for b in hits:
                seen.add((norm(b), show["date"]))
            alerts.append({**show, "band": ", ".join(hits)})
    alerts.sort(key=lambda a: a["date"])
    return alerts[:12]


class TextStream(HTMLParser):
    """Turns a page into a list of (text, link) pieces in reading order."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.href, self.skip = [], None, 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        if tag == "a":
            self.href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self.skip = max(0, self.skip - 1)
        if tag == "a":
            self.href = None

    def handle_data(self, data):
        t = re.sub(r"\s+", " ", data).strip()
        if t and not self.skip:
            self.out.append((t, self.href))


RR_DATE = re.compile(r"^(Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day,\s+([A-Z][a-z]{2})\s+(\d{1,2}),\s+(\d{4})")
RR_JUNK = re.compile(r"^(buy tickets|more info|tickets|sold out|on sale|presale|event calendar|upcoming events|load more|"
                     r"skip to main content|cancelled|postponed|rescheduled|view details|learn more)$", re.I)


def build_redrocks():
    """Upcoming shows from Red Rocks Amphitheatre's official event calendar."""
    try:
        p = TextStream()
        p.feed(get("https://www.redrocksonline.com/events/").decode("utf-8", "replace"))
    except Exception as e:
        print(f"  red rocks failed: {e}", file=sys.stderr)
        return []
    toks, shows, today = p.out, [], datetime.now(timezone.utc).date().isoformat()
    for i, (text, href) in enumerate(toks):
        m = RR_DATE.match(text)
        if not m:
            continue
        try:
            date = datetime.strptime(f"{m.group(2)} {m.group(3)} {m.group(4)}", "%b %d %Y").date().isoformat()
        except ValueError:
            continue
        j = i - 1
        while j >= 0 and (RR_JUNK.match(toks[j][0]) or len(toks[j][0]) < 2):
            j -= 1
        if j < 0:
            continue
        name, link = toks[j]
        support = ""
        if i + 1 < len(toks) and not RR_DATE.match(toks[i + 1][0]) and not RR_JUNK.match(toks[i + 1][0]):
            nxt = toks[i + 1][0]
            if i + 2 < len(toks) and RR_DATE.match(toks[i + 2][0]):
                nxt = ""  # that's the next show's name, not an opener
            support = nxt[:120] if nxt != name else ""
        link = link or href or "https://www.redrocksonline.com/events/"
        if link.startswith("/"):
            link = "https://www.redrocksonline.com" + link
        if date >= today and not any(s["name"] == name and s["date"] == date for s in shows):
            shows.append({"name": name, "date": date, "support": support, "url": link, "venue": "Red Rocks Amphitheatre"})
    shows.sort(key=lambda s: s["date"])
    return shows[:10]


def build_nola():
    """A few recent New Orleans brass band and jazz headlines."""
    items = []
    for q in ('"brass band" "New Orleans" when:14d', '"New Orleans" jazz musicians when:7d'):
        try:
            items += parse(fetch(q), 14)
        except Exception as e:
            print(f"  nola feed failed: {e}", file=sys.stderr)
        time.sleep(1)
    items = [i for i in items if not matches(i["domain"], PAYWALLED) and not OPINION.search(i["title"]) and len(i["title"]) > 25]
    items.sort(key=lambda i: i["published"], reverse=True)
    out, seen = [], []
    for i in items:
        tk = tokens(i["title"])
        if any(same_story(tk, s) for s in seen):
            continue
        seen.append(tk)
        out.append(i)
        if len(out) == 4:
            break
    return out


# ---------------------------------------------------------------- Costco deals

def build_costco():
    try:
        root = ET.fromstring(get("https://www.costcoinsider.com/feed/"))
    except Exception as e:
        print(f"  costco feed failed: {e}", file=sys.stderr)
        return []
    posts = []
    for it in root.iter("item"):
        try:
            pub = parsedate_to_datetime(it.findtext("pubDate")).astimezone(timezone.utc).isoformat()
        except Exception:
            pub = datetime.now(timezone.utc).isoformat()
        posts.append({"title": html.unescape((it.findtext("title") or "").strip()), "link": it.findtext("link") or "",
                      "published": pub, "source": "Costco Insider"})
    return posts[:8]


def main():
    try:
        old = json.load(open(OUT))
    except Exception:
        old = {}
    seen = []
    data = {"updated": datetime.now(timezone.utc).isoformat()}
    for section in ("denver", "rutherford"):
        stories = build(section, seen)
        print(f"{section}: {len(stories)} stories")
        # If a feed is down, keep the last stories instead of showing an empty section.
        data[section] = stories if stories else old.get(section, [])
    events = build_events()
    print(f"events: {len(events.get('items', []))} from {events.get('title')}")
    if not events.get("items") and old.get("events", {}).get("items") and old["events"].get("link") == events.get("link"):
        events = old["events"]
    if not events.get("items"):
        events["guides"] = build_guides()
        print(f"  backup guides: {len(events['guides'])}")
    data["events"] = events
    concerts = build_concerts()
    print(f"concerts: {len(concerts)}")
    data["concerts"] = concerts
    redrocks = build_redrocks()
    print(f"red rocks: {len(redrocks)}")
    data["redrocks"] = redrocks if redrocks else [r for r in old.get("redrocks", [])
                                                  if r.get("date", "") >= datetime.now(timezone.utc).date().isoformat()]
    alerts = build_alerts(data["redrocks"])
    print(f"favorite band alerts: {len(alerts)}")
    data["alerts"] = alerts
    nola = build_nola()
    print(f"nola: {len(nola)}")
    data["nola"] = nola if nola else old.get("nola", [])
    costco = build_costco()
    print(f"costco: {len(costco)}")
    data["costco"] = costco if costco else old.get("costco", [])
    with open(OUT, "w") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
