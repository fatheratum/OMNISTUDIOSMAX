"""
OMNISTUDIOSMAX :: TREND INGEST
Pulls what people are actually searching and posting, and converts it into
concepts the reasoning engine can shoot.

Honest source status:
  Google Trends RSS  no auth, no key, reliable            WORKS
  Reddit .json       no auth, needs a real User-Agent     WORKS
  Hacker News API    no auth, fully open                  WORKS
  Wikipedia pageviews no auth, official REST              WORKS
  TikTok             no public unauthenticated API. Their web endpoints
                     require signed device params and block datacenter IPs
                     outright, so a Railway/Vercel box gets 403 every time.
                     Included as best-effort; expect it to fail off-device.
                     It has a better chance from Termux on mobile data.

stdlib only.
"""

import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

UA = ("Mozilla/5.0 (Linux; Android 14; SM-S911B) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36")
TIMEOUT = 20


def _get(url, headers=None, timeout=TIMEOUT):
    req = urllib.request.Request(url, headers=dict({"User-Agent": UA}, **(headers or {})))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf8", "replace")


def google_trends(geo="US", limit=20):
    """Daily trending searches. No auth."""
    url = "https://trends.google.com/trending/rss?geo=%s" % geo
    try:
        root = ET.fromstring(_get(url))
    except Exception as e:
        return {"source": "google_trends", "ok": False, "error": str(e)[:120], "items": []}
    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        traffic = ""
        for child in it:
            if child.tag.endswith("approx_traffic"):
                traffic = (child.text or "").strip()
        items.append({"title": title, "volume": traffic, "geo": geo})
        if len(items) >= limit:
            break
    return {"source": "google_trends", "ok": True, "items": items}


def reddit(sub="all", listing="hot", limit=20):
    """Public .json. No auth. Needs a browser User-Agent or you get 429."""
    url = "https://www.reddit.com/r/%s/%s.json?limit=%d" % (sub, listing, limit)
    try:
        d = json.loads(_get(url))
    except Exception as e:
        return {"source": "reddit", "ok": False, "error": str(e)[:120], "items": []}
    items = [{"title": c["data"].get("title", ""),
              "score": c["data"].get("score", 0),
              "sub": c["data"].get("subreddit", sub),
              "comments": c["data"].get("num_comments", 0)}
             for c in d.get("data", {}).get("children", [])]
    return {"source": "reddit", "ok": True, "items": items}


def hackernews(limit=20):
    """Firebase API, fully open."""
    try:
        ids = json.loads(_get("https://hacker-news.firebaseio.com/v0/topstories.json"))[:limit]
    except Exception as e:
        return {"source": "hackernews", "ok": False, "error": str(e)[:120], "items": []}
    items = []
    for i in ids:
        try:
            s = json.loads(_get("https://hacker-news.firebaseio.com/v0/item/%d.json" % i))
            items.append({"title": s.get("title", ""), "score": s.get("score", 0),
                          "comments": s.get("descendants", 0)})
        except Exception:
            continue
    return {"source": "hackernews", "ok": True, "items": items}


def wikipedia_top(project="en.wikipedia", date=None, limit=20):
    """Official pageviews REST API. No auth."""
    import datetime
    d = date or (datetime.date.today() - datetime.timedelta(days=2))
    if isinstance(d, str):
        y, m, dd = d.split("-")
    else:
        y, m, dd = "%04d" % d.year, "%02d" % d.month, "%02d" % d.day
    url = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/top/"
           "%s/all-access/%s/%s/%s" % (project, y, m, dd))
    try:
        data = json.loads(_get(url))
    except Exception as e:
        return {"source": "wikipedia", "ok": False, "error": str(e)[:120], "items": []}
    arts = data.get("items", [{}])[0].get("articles", [])[:limit + 4]
    items = [{"title": a["article"].replace("_", " "), "views": a.get("views", 0)}
             for a in arts if a["article"] not in ("Main_Page", "Special:Search")][:limit]
    return {"source": "wikipedia", "ok": True, "items": items}


def tiktok(tag="fyp", limit=15):
    """
    Best-effort only. TikTok requires signed device params on its web endpoints
    and blocks datacenter egress. This will usually fail from a server; it has
    a better chance from Termux on a mobile connection.
    """
    url = "https://www.tiktok.com/tag/%s" % urllib.parse.quote(tag)
    try:
        html = _get(url, {"Accept": "text/html", "Referer": "https://www.tiktok.com/"})
    except Exception as e:
        return {"source": "tiktok", "ok": False,
                "error": "blocked (%s) — expected off-device" % str(e)[:60], "items": []}
    m = re.search(r'id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
                  html, re.S)
    if not m:
        return {"source": "tiktok", "ok": False,
                "error": "no rehydration payload — endpoint changed or gated",
                "items": []}
    try:
        data = json.loads(m.group(1))
    except Exception as e:
        return {"source": "tiktok", "ok": False, "error": str(e)[:120], "items": []}
    items, seen = [], set()
    for desc in re.findall(r'"desc":"(.{4,140}?)"', json.dumps(data))[:limit * 3]:
        d = desc.encode().decode("unicode_escape", "replace").strip()
        if d and d not in seen:
            seen.add(d)
            items.append({"title": d, "tag": tag})
        if len(items) >= limit:
            break
    return {"source": "tiktok", "ok": bool(items), "items": items}


SOURCES = {"google": google_trends, "reddit": reddit, "hackernews": hackernews,
           "wikipedia": wikipedia_top, "tiktok": tiktok}


def harvest(sources=("google", "reddit", "wikipedia"), log=print):
    out = {}
    for s in sources:
        fn = SOURCES.get(s)
        if not fn:
            continue
        r = fn()
        out[s] = r
        if log:
            log("  %-11s %s  %d items%s" % (
                s, "OK  " if r["ok"] else "FAIL",
                len(r["items"]), "" if r["ok"] else "  " + r.get("error", "")))
    return out


# ---------- trend -> shootable concept ----------

STOPWORDS = set("the a an and or of in on to for with is are was were this that "
                "how why what when who new best top just my your his her its".split())

TREATMENTS = [
    ("%s, shot as a slow observational documentary portrait", "nature", "kishotenketsu"),
    ("%s, rendered as a high-gloss product campaign", "luxury", "spot"),
    ("%s, staged as a nocturnal thriller in a rain-lit city", "noir", "three_act"),
    ("%s, treated as an editorial fashion story", "fashion", "lookbook"),
    ("%s, imagined at cosmic scale, vast and silent", "cosmic", "three_act"),
]


def to_concepts(harvested, count=5):
    """Turn raw trend titles into concepts with a structure and mood attached."""
    pool = []
    for src, r in harvested.items():
        if not r.get("ok"):
            continue
        for it in r["items"]:
            t = re.sub(r"\s+", " ", it.get("title", "")).strip()
            if 8 < len(t) < 110:
                weight = it.get("score", 0) or it.get("views", 0) or 1
                pool.append((t, src, weight))
    pool.sort(key=lambda x: -x[2])

    concepts, used = [], set()
    for i, (title, src, w) in enumerate(pool):
        core = " ".join(x for x in title.split() if x.lower() not in STOPWORDS)[:80]
        if not core or core.lower() in used:
            continue
        used.add(core.lower())
        tmpl, mood, structure = TREATMENTS[len(concepts) % len(TREATMENTS)]
        concepts.append({"concept": tmpl % core, "source": src, "seed_title": title,
                         "mood": mood, "structure": structure, "weight": w})
        if len(concepts) >= count:
            break
    return concepts


if __name__ == "__main__":
    h = harvest()
    print()
    for c in to_concepts(h):
        print("[%s] %s" % (c["source"], c["concept"]))
        print("    mood=%s structure=%s" % (c["mood"], c["structure"]))
