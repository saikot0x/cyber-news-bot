#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cyber News Bot -> Discord

  Bangladesh cyber news -> Discord #bd-news     (secret: DISCORD_BD_WEBHOOK)
  World cyber news      -> Discord #world-news  (secret: DISCORD_WORLD_WEBHOOK)

Usage:
  python news_bot.py alert   # BD + global cyber sites       (every 30 min)
  python news_bot.py world   # country wise world news       (every 3 hours)
  python news_bot.py daily   # alert + world together
  DRY_RUN=1 python news_bot.py daily   # kono kichu pathabe na, shudhu dekhabe
"""
import calendar
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

import feedparser
import requests

# =====================================================================
# SETTINGS
# =====================================================================
BD_WEBHOOK = os.environ.get("DISCORD_BD_WEBHOOK", "").strip()
WORLD_WEBHOOK = os.environ.get("DISCORD_WORLD_WEBHOOK", "").strip()
DRY_RUN = bool(os.environ.get("DRY_RUN"))
STRICT_COUNTRY = os.environ.get("STRICT_COUNTRY", "1") != "0"   # 1 = headline e desher nam thakte hobe

SEEN_FILE = os.environ.get("SEEN_FILE", "seen.json")
LATEST_FILE = os.environ.get("LATEST_FILE", "latest.json")   # Discord /news command ei file pore
LATEST_HOURS = 48          # latest.json e koto ghontar khobor rakhbe
FETCH_IMAGES = os.environ.get("FETCH_IMAGES", "1") != "0"   # chhobi na thakle article theke chhobi ante cheshta
MAX_IMAGE_FETCH = 40       # ek run e max koyta khoborer jonno chhobi khujbe

MAX_AGE_HOURS = 36        # er cheye purono khobor ashbe na
FUZZY_WINDOW_HOURS = 72   # ek-i ghotonar onno headline ei somoyer moddhe dhora hobe
DUP_SIMILARITY = 0.5      # headline koto mille "ek-i khobor" dhorbe (0-1)
MAX_BD = 25               # ek run e BD te max koyta
MAX_GLOBAL = 20           # ek run e Global e max koyta
PER_COUNTRY = 4           # prottek desh theke max koyta
BATCH = 8                 # ek Discord message e koyta card
BD_TZ = timezone(timedelta(hours=6))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
    "Accept": "application/rss+xml, application/xml, text/xml, */*",
}

COLOR_BD = 0x006A4E
COLOR_GLOBAL = 0xE5A100
COLOR_COUNTRY = 0x2B7DE9

# =====================================================================
# CYBER RELEVANCE FILTER (shudhu cyber khobor jeno ashe)
# =====================================================================
CYBER_EN = (
    r"cyber\w*|hack(?:ed|er|ers|ing|s)?|ransomware|malware|spyware|infostealer|botnet|ddos|"
    r"phishing|vishing|smishing|data (?:breach\w*|leak\w*|theft)|security breach\w*|"
    r"zero-?day|vulnerabilit\w+|cve-\d{4}-\d+|remote code execution|backdoor|trojan|"
    r"dark ?web|credential (?:theft|stuffing)|account takeover|identity theft|"
    r"(?:online|cyber|crypto|investment|mobile banking) (?:fraud|scam)s?|"
    r"supply[- ]chain attack|stolen data|leaked data|apt\d+"
)
EN_RE = re.compile(r"(?<![a-z0-9])(?:" + CYBER_EN + r")(?![a-z0-9])", re.IGNORECASE)

CYBER_BN = (
    "সাইবার|হ্যাক|ডেটা ফাঁস|ডাটা ফাঁস|তথ্য ফাঁস|তথ্য চুরি|ফিশিং|ানসমওয়্যার|"
    "ম্যালওয়্যার|অনলাইন প্রতারণা|অনলাইন জালিয়াতি|ডিজিটাল নিরাপত্তা"
)
BN_RE = re.compile(CYBER_BN)

# je khoborgulo cyber noy kintu shobdo mile jay ("hacked to death", "Cyber Monday")
BAD_EN = re.compile(
    r"hacked to death|hacked dead|hacked (?:him|her|them)\b|life ?hacks?|growth ?hack\w*|"
    r"hackathon\w*|cyber ?monday|cyber ?week|cybertruck|cyber ?cafe|black friday",
    re.IGNORECASE,
)
BAD_BN = re.compile("কুপিয়ে|ভাইরাস|করোনা|হ্যাকাথন")


def is_cyber(text):
    if not text or BAD_EN.search(text) or BAD_BN.search(text):
        return False
    return bool(EN_RE.search(text) or BN_RE.search(text))


# =====================================================================
# SOURCES
# =====================================================================
def gnews(q, lang="en"):
    if lang == "bn":
        hl, gl, ceid = "bn", "BD", "BD:bn"
    elif lang == "bd_en":
        hl, gl, ceid = "en-BD", "BD", "BD:en"
    else:
        hl, gl, ceid = "en-US", "US", "US:en"
    return f"https://news.google.com/rss/search?q={quote(q)}&hl={hl}&gl={gl}&ceid={ceid}"


CYBER_Q = '(cyberattack OR "cyber attack" OR hacked OR "data breach" OR ransomware OR malware OR phishing)'

# ---- Bangladesh ----
BD_DIRECT = [  # shorashori feed, cyber filter hobe
    ("The Daily Star", "https://www.thedailystar.net/rss.xml"),
    ("Prothom Alo", "https://www.prothomalo.com/feed"),
    ("TBS News", "https://www.tbsnews.net/rss.xml"),
]

BD_SITES = [
    "thedailystar.net", "prothomalo.com", "tbsnews.net", "dhakatribune.com",
    "bdnews24.com", "jagonews24.com", "jugantor.com", "kalerkantho.com",
    "samakal.com", "ittefaq.com.bd", "bd-pratidin.com", "somoynews.tv",
    "jamuna.tv", "channel24bd.tv", "ekattor.tv", "dbcnews.tv",
    "dhakapost.com", "dailysun.com", "newagebd.net", "bssnews.net",
    "banglanews24.com", "risingbd.com", "kalbela.com", "dailynayadiganta.com",
    "observerbd.com", "financialexpress.com.bd",
]
BD_KW_Q = '(সাইবার OR হ্যাক OR হ্যাকার OR "তথ্য ফাঁস" OR ফিশিং OR cyber OR hacked OR "data breach" OR ransomware)'

BD_GNEWS = [
    ("GNews BD (bn)", gnews("সাইবার OR হ্যাকিং OR সাইবার হামলা OR তথ্য ফাঁস OR অনলাইন প্রতারণা when:2d", "bn")),
    ("GNews BD (en)", gnews("Bangladesh " + CYBER_Q + " when:2d", "bd_en")),
]
for _i in range(0, len(BD_SITES), 5):
    _grp = " OR ".join("site:" + d for d in BD_SITES[_i:_i + 5])
    BD_GNEWS.append((f"BD group {_i // 5 + 1}", gnews(f"({_grp}) {BD_KW_Q} when:2d", "bn")))

# ---- Global cyber sites ----
GLOBAL_TRUSTED = [  # shob khoborj cyber, filter lagbe na
    ("The Hacker News", "https://feeds.feedburner.com/TheHackersNews"),
    ("Krebs on Security", "https://krebsonsecurity.com/feed/"),
    ("BleepingComputer", gnews("site:bleepingcomputer.com when:2d")),
]
GLOBAL_CISA = [("CISA", "https://www.cisa.gov/cybersecurity-advisories/all.xml")]
GLOBAL_FILTERED = [  # onno site, cyber filter hobe
    ("Security sites", gnews(
        "(site:therecord.media OR site:securityweek.com OR site:helpnetsecurity.com "
        "OR site:darkreading.com OR site:theregister.com) when:2d")),
]

# ---- Country wise world news: (label, search name, title-te thakar shobdo) ----
COUNTRIES = [
    ("🇮🇳 India", "India", r"india|indian"),
    ("🇵🇰 Pakistan", "Pakistan", r"pakistan\w*"),
    ("🇳🇵 Nepal", "Nepal", r"nepal\w*"),
    ("🇱🇰 Sri Lanka", "Sri Lanka", r"sri lanka\w*"),
    ("🇨🇳 China", "China", r"china|chinese|hong kong"),
    ("🇯🇵 Japan", "Japan", r"japan\w*"),
    ("🇰🇷 South Korea", "South Korea", r"south korea\w*|seoul"),
    ("🇰🇵 North Korea", "North Korea", r"north korea\w*|pyongyang|lazarus"),
    ("🇸🇬 Singapore", "Singapore", r"singapore\w*"),
    ("🇲🇾 Malaysia", "Malaysia", r"malaysia\w*"),
    ("🇮🇩 Indonesia", "Indonesia", r"indonesia\w*"),
    ("🇦🇪 UAE", "UAE", r"uae|emirates|dubai|abu dhabi"),
    ("🇸🇦 Saudi Arabia", "Saudi Arabia", r"saudi\w*"),
    ("🇮🇱 Israel", "Israel", r"israel\w*"),
    ("🇮🇷 Iran", "Iran", r"iran\w*"),
    ("🇹🇷 Turkey", "Turkey", r"turkey|turkish|türkiye"),
    ("🇷🇺 Russia", "Russia", r"russia\w*"),
    ("🇺🇦 Ukraine", "Ukraine", r"ukrain\w*"),
    ("🇬🇧 United Kingdom", "United Kingdom", r"uk|u\.k\.|britain|british|england|london"),
    ("🇩🇪 Germany", "Germany", r"german\w*"),
    ("🇫🇷 France", "France", r"france|french"),
    ("🇮🇹 Italy", "Italy", r"ital(?:y|ian)"),
    ("🇺🇸 United States", "United States",
     r"u\.s\.|united states|american|america|usa|fbi|doj|pentagon|white house"),
    ("🇨🇦 Canada", "Canada", r"canad\w*"),
    ("🇧🇷 Brazil", "Brazil", r"brazil\w*"),
    ("🇦🇺 Australia", "Australia", r"australia\w*"),
    ("🇿🇦 South Africa", "South Africa", r"south africa\w*"),
    ("🇳🇬 Nigeria", "Nigeria", r"nigeria\w*"),
]


def country_filter(alias):
    rx = re.compile(r"(?<![a-z])(?:" + alias + r")(?![a-z])", re.IGNORECASE)
    return lambda title: bool(rx.search(title))


# =====================================================================
# TEXT HELPERS
# =====================================================================
TOKEN_RE = re.compile(r"[^\s.,;:!?\"'’“”‘\-–—|()\[\]{}/…·।]+")
STOP = {
    "the", "and", "for", "with", "from", "that", "this", "has", "have", "after",
    "over", "into", "amid", "says", "said", "new", "its", "are", "was", "were",
    "will", "how", "why", "what", "who", "about", "than", "hits", "hit", "by",
}


def tokens(title):
    out = set()
    t = title.lower()
    # "cyber attack" / "cyber-attack" ke "cyberattack" er moto ek kore nei
    t = re.sub(r"cyber[\s-]+(attack|security|crime|criminal|threat)", r"cyber\1", t)
    t = t.replace("data breach", "databreach").replace("data leak", "databreach")
    for w in TOKEN_RE.findall(t):
        if w in STOP:
            continue
        if w.isascii() and len(w) < 3:
            continue
        out.add(w)
    return out


def norm_link(link):
    if not link:
        return ""
    parts = urlsplit(link.strip())
    if "news.google.com" in parts.netloc:
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    drop = ("utm_", "fbclid", "gclid", "ref=", "oc=")
    query = "&".join(p for p in parts.query.split("&") if p and not p.lower().startswith(drop))
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path.rstrip("/"), query, ""))


def clean(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def get_summary(entry, title):
    raw = entry.get("summary", "") or ""
    if not raw or "news.google.com" in raw:
        return ""
    t = clean(raw)
    t = re.sub(r"\s*The post .{0,300}? appeared first on .{0,100}$", "", t).strip()
    t = re.sub(r"^View CSAF( Summary)?\s*", "", t)
    if len(t) < 40 or t.lower() == title.lower() or t.lower().startswith(title.lower()[:40]):
        return ""
    if len(t) > 220:
        t = t[:220].rsplit(" ", 1)[0] + "…"
    return t


def get_image(entry):
    for key in ("media_thumbnail", "media_content"):
        for m in entry.get(key, []) or []:
            u = m.get("url")
            if u and u.startswith("http"):
                return u
    for e in entry.get("enclosures", []) or []:
        if e.get("type", "").startswith("image") and e.get("href", "").startswith("http"):
            return e["href"]
    blob = (entry.get("summary", "") or "") + " ".join(
        c.get("value", "") for c in (entry.get("content") or []))
    m = re.search(r'<img[^>]+src=["\']([^"\']+)', blob)
    if m and m.group(1).startswith("http"):
        return m.group(1)
    return None


def entry_ts(entry):
    for k in ("published_parsed", "updated_parsed"):
        t = entry.get(k)
        if t:
            try:
                return calendar.timegm(t)
            except Exception:
                pass
    return None


def label_and_title(entry, default):
    title = re.sub(r"\s+", " ", html.unescape(entry.get("title") or "")).strip()
    src = entry.get("source")
    name = src.get("title") if src else None
    if name:
        suffix = " - " + name
        if title.endswith(suffix):
            title = title[: -len(suffix)].rstrip()
        return name.strip(), title
    return default, title


# =====================================================================
# DUPLICATE CONTROL (ek khobor bar bar ashbe na)
# =====================================================================
class Dedupe:
    """
    1) link mille -> duplicate (shorboda)
    2) headline hubohu mille -> duplicate (shorboda)
    3) headline proay mille (Jaccard) -> duplicate (shudhu FUZZY_WINDOW_HOURS er moddhe)
    seen.json e save thake, tai GitHub Actions e protibar mone rakhe.
    """

    def __init__(self, path):
        self.path = path
        data = {}
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        if isinstance(data, list):
            data = {"links": data}
        self.links = list(data.get("links", []))
        self.titles = [list(t) for t in data.get("titles", [])]   # [key, unix_ts]
        self.is_new_state = not self.links
        self.link_set = set(self.links)
        self.title_keys = {t[0] for t in self.titles}
        self.recent = [(set(k.split()), ts) for k, ts in self.titles]
        self.p_links, self.p_keys, self.p_sets = set(), set(), []

    @staticmethod
    def key(toks):
        return " ".join(sorted(toks))

    def is_dup(self, link, toks, fuzzy=True):
        if link in self.link_set or link in self.p_links:
            return True
        k = self.key(toks)
        if k and (k in self.title_keys or k in self.p_keys):
            return True
        if not fuzzy or len(toks) < 3:
            return False
        cutoff = time.time() - FUZZY_WINDOW_HOURS * 3600
        for s, ts in self.recent:
            if ts >= cutoff and self._similar(toks, s):
                return True
        for s in self.p_sets:
            if self._similar(toks, s):
                return True
        return False

    @staticmethod
    def _similar(a, b):
        inter = len(a & b)
        return inter >= 3 and inter / len(a | b) >= DUP_SIMILARITY

    def reserve(self, item):
        """ei run e dhora hoyeche (pathano hoyni ekhono)"""
        self.p_links.add(item["link"])
        self.p_keys.add(self.key(item["toks"]))
        self.p_sets.append(item["toks"])

    def commit(self, items):
        """Discord e successfully gele permanent mone rakho"""
        now = time.time()
        for it in items:
            if it["link"] not in self.link_set:
                self.links.append(it["link"])
                self.link_set.add(it["link"])
            k = self.key(it["toks"])
            if k and k not in self.title_keys:
                self.titles.append([k, now])
                self.title_keys.add(k)
                self.recent.append((set(k.split()), now))

    def save(self):
        if DRY_RUN:
            return
        data = {"v": 2, "links": self.links[-20000:], "titles": self.titles[-4000:]}
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, self.path)


# =====================================================================
# FETCH + COLLECT
# =====================================================================
def fetch(url):
    for attempt in range(4):
        try:
            r = requests.get(url, headers=HEADERS, timeout=25)
        except requests.exceptions.RequestException as e:
            wait = 4 * (attempt + 1)
            print(f"[retry] {type(e).__name__}, {wait}s: {url[:60]}")
            time.sleep(wait)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            wait = 10 * (attempt + 1)
            print(f"[retry] HTTP {r.status_code}, {wait}s: {url[:60]}")
            time.sleep(wait)
            continue
        if r.status_code != 200:
            print(f"[warn] HTTP {r.status_code}: {url[:70]}")
            return []
        return feedparser.parse(r.content).entries
    print(f"[warn] gave up: {url[:70]}")
    return []


def collect(sources, dd, per_source, trusted=False, title_ok=None):
    results = []
    for default, url in sources:
        now = time.time()
        cands = []
        for entry in fetch(url):
            link = norm_link(entry.get("link"))
            if not link:
                continue
            ts = entry_ts(entry)
            if ts and now - ts > MAX_AGE_HOURS * 3600:
                continue
            source, title = label_and_title(entry, default)
            if not title:
                continue
            if not trusted and not is_cyber(title):
                continue
            if title_ok and not title_ok(title):
                continue
            toks = tokens(title)
            if dd.is_dup(link, toks, fuzzy=not trusted):
                continue
            cands.append({
                "source": source, "title": title, "link": link, "toks": toks, "ts": ts,
                "summary": get_summary(entry, title), "image": get_image(entry),
            })
        cands.sort(key=lambda x: x["ts"] or 0, reverse=True)
        taken = 0
        for it in cands:
            if taken >= per_source:
                break
            if dd.is_dup(it["link"], it["toks"], fuzzy=not trusted):
                continue
            dd.reserve(it)
            results.append(it)
            taken += 1
        time.sleep(1.5)
    return results


def newest_first(items, limit):
    items.sort(key=lambda x: x["ts"] or 0, reverse=True)
    return items[:limit]


# =====================================================================
# THUMBNAIL (RSS e chhobi na thakle article page theke og:image ane)
# =====================================================================
_img_budget = [0]


def og_image(url):
    try:
        with requests.get(url, headers=HEADERS, timeout=12, stream=True) as r:
            if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
                return None
            raw = b""
            for chunk in r.iter_content(65536):
                raw += chunk
                if len(raw) > 262144 or b"</head>" in raw:
                    break
            text = raw.decode(r.encoding or "utf-8", errors="ignore")
    except Exception:
        return None
    for tag in re.findall(r"<meta[^>]+>", text, re.IGNORECASE):
        if re.search(r'(?:property|name)=["\'](?:og:image(?::secure_url)?|twitter:image(?::src)?)["\']',
                     tag, re.IGNORECASE):
            m = re.search(r'content=["\']([^"\']+)', tag, re.IGNORECASE)
            if m:
                u = urljoin(url, html.unescape(m.group(1)))
                if u.startswith("http"):
                    return u
    return None


def resolve_google(url):
    """Google News er redirect link theke asol article link ber kore (na pele None)"""
    try:
        from googlenewsdecoder import gnewsdecoder
    except ImportError:
        return None
    try:
        res = gnewsdecoder(url, interval=1)
        if res.get("status"):
            return res.get("decoded_url")
    except Exception:
        pass
    return None


def enrich_images(items):
    if not FETCH_IMAGES:
        return
    for it in items:
        if it["image"] or _img_budget[0] >= MAX_IMAGE_FETCH:
            continue
        _img_budget[0] += 1
        url = it["link"]
        if "news.google.com" in url:
            url = resolve_google(url)
            if not url:
                continue
        it["image"] = og_image(url)
        time.sleep(0.5)


# =====================================================================
# LATEST.JSON (Discord /news command ei file theke porbe)
# =====================================================================
class Latest:
    def __init__(self, path):
        self.path = path
        self.sections = {}
        self.changed = False
        try:
            with open(path, encoding="utf-8") as f:
                self.sections = json.load(f).get("sections", {})
        except (FileNotFoundError, json.JSONDecodeError):
            pass

    def add(self, key, items):
        cur = self.sections.setdefault(key, [])
        have = {x["link"] for x in cur}
        for it in items:
            if it["link"] in have:
                continue
            cur.append({
                "source": it["source"], "title": it["title"], "link": it["link"],
                "summary": (it["summary"] or "")[:160], "ts": int(it["ts"] or time.time()),
            })
            have.add(it["link"])
            self.changed = True

    def save(self):
        if DRY_RUN:
            return
        cutoff = time.time() - LATEST_HOURS * 3600
        for key in list(self.sections):
            items = [x for x in self.sections[key] if x["ts"] >= cutoff]
            items.sort(key=lambda x: x["ts"], reverse=True)
            cap = 80 if "Bangladesh" in key else 60 if "Global" in key else 15
            items = items[:cap]
            if len(items) != len(self.sections[key]):
                self.changed = True
            if items:
                self.sections[key] = items
            else:
                del self.sections[key]
        if not self.changed:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"updated": int(time.time()), "sections": self.sections},
                      f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, self.path)


LATEST = Latest(LATEST_FILE)


# =====================================================================
# DISCORD
# =====================================================================
def make_embed(it, color, thumbs=True):
    e = {
        "title": it["title"][:250],
        "url": it["link"],
        "color": color,
        "author": {"name": it["source"][:100]},
    }
    if it["summary"]:
        e["description"] = it["summary"]
    if thumbs and it["image"]:
        e["thumbnail"] = {"url": it["image"]}
    if it["ts"]:
        e["timestamp"] = datetime.fromtimestamp(it["ts"], timezone.utc).isoformat()
    return e


def post_discord(hook, payload):
    for attempt in range(5):
        try:
            r = requests.post(hook, json=payload, timeout=30)
        except requests.exceptions.RequestException as e:
            wait = 5 * (attempt + 1)
            # URL (token) log e chhapa hoy na, shudhu error er dhoron
            print(f"[retry] discord connection problem ({type(e).__name__}), {wait}s")
            time.sleep(wait)
            continue
        if r.status_code == 429:
            try:
                wait = float(r.json().get("retry_after", 5))
            except Exception:
                wait = 5
            time.sleep(min(wait, 60) + 1)
            continue
        return r
    return None


def send_section(hook, title, items, color, dd):
    """items ke batch kore pathay; shafollo hole dd te permanent save kore"""
    if not items:
        return 0
    LATEST.add(title, items)
    if DRY_RUN:
        print(f"\n=== {title} ({len(items)}) ===")
        for it in items:
            print(f"  [{it['source']}] {it['title']}  img={'Y' if it['image'] else 'N'}")
        return len(items)
    if not hook:
        print(f"[skip] {title}: webhook set kora nei")
        return 0
    enrich_images(items)
    stamp = datetime.now(BD_TZ).strftime("%d %b, %I:%M %p")
    sent = 0
    for i in range(0, len(items), BATCH):
        batch = items[i:i + BATCH]
        payload = {
            "username": "Cyber News",
            "allowed_mentions": {"parse": []},
            "embeds": [make_embed(it, color) for it in batch],
        }
        if i == 0:
            payload["content"] = f"**{title}** · {stamp}"
        r = post_discord(hook, payload)
        if r is not None and r.status_code == 400:   # chhobir link kharap hole chhobi chhara pathai
            payload["embeds"] = [make_embed(it, color, thumbs=False) for it in batch]
            r = post_discord(hook, payload)
        if r is not None and r.ok:
            dd.commit(batch)
            dd.save()
            sent += len(batch)
        else:
            code = r.status_code if r is not None else None
            body = r.text[:150] if r is not None else ""
            print(f"[discord error] {title}: {code} {body}")
        time.sleep(2)
    return sent


# =====================================================================
# MAIN
# =====================================================================
def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "alert"
    if mode not in ("alert", "world", "daily"):
        mode = "alert"

    if not DRY_RUN and not (BD_WEBHOOK or WORLD_WEBHOOK):
        print("[info] webhook set kora nei: silent mode (channel e kichu pathabe na, shudhu latest.json update hobe)")

    dd = Dedupe(SEEN_FILE)
    total = 0

    if mode in ("alert", "daily"):
        bd = collect(BD_DIRECT, dd, 4)
        bd += collect(BD_GNEWS, dd, 8)
        total += send_section(BD_WEBHOOK, "🇧🇩 Bangladesh", newest_first(bd, MAX_BD), COLOR_BD, dd)

        g = collect(GLOBAL_TRUSTED, dd, 5, trusted=True)
        g += collect(GLOBAL_CISA, dd, 3, trusted=True)
        g += collect(GLOBAL_FILTERED, dd, 8)
        total += send_section(WORLD_WEBHOOK, "🌍 Global cyber sites",
                              newest_first(g, MAX_GLOBAL), COLOR_GLOBAL, dd)

    if mode in ("world", "daily"):
        for label, cname, alias in COUNTRIES:
            q = f'"{cname}" {CYBER_Q} when:2d'
            items = collect([(label, gnews(q))], dd, PER_COUNTRY,
                           title_ok=country_filter(alias) if STRICT_COUNTRY else None)
            total += send_section(WORLD_WEBHOOK, label, items, COLOR_COUNTRY, dd)

    dd.save()
    LATEST.save()
    print(f"[done] mode={mode} sent={total}" + (" (dry run)" if DRY_RUN else ""))


if __name__ == "__main__":
    main()
