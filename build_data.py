#!/usr/bin/env python3
"""프리스토리지 3채널(유튜브 · 쓰레드 · 인스타) · 쿠팡 파트너스 통합 보드 — 정적 데이터 빌더.

GitHub Pages(https://apthink-cyber.github.io/freestorage-board/)에 올리는
정적 대시보드용 `data.json` 과 `images/` 를 만든다. mini-apps/shorts-partners-board/app.py 의
데이터 조립 로직을 그대로 옮겨 쓰되, 서버(Flask) 없이 한 번에 파일로 굽는다.

읽는 것
  - <workspace>/deals/products.json
  - <workspace>/scheduled-actions/*/notes.md (6개: 이슈/쿠팡 쇼츠 · 쓰레드 · 인스타)
  - 프리스토리지 유튜브 채널 RSS (실패하면 캐시로 대체)
  - <out>/partners_snapshot.json (있으면)

쓰는 것
  - <out>/data.json
  - <out>/images/p<id>.jpg (deals/images 에서 복사)

사용법
  python3 build_data.py
  python3 build_data.py --workspace /workspace --out .
  python3 build_data.py --no-rss          # RSS 없이 notes.md + 캐시만으로 빌드
"""

import argparse
import glob
import json
import os
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

KST = timezone(timedelta(hours=9))

CHANNEL_ID = "UCxegvDK3-5_y73hurMirgOw"
FEED_URL = "https://www.youtube.com/feeds/videos.xml?channel_id=%s" % CHANNEL_ID
RSS_TTL = 300

CHANNEL_URL = "https://www.youtube.com/@프리스토리지"
THREADS_URL = "https://www.threads.com/@freestorage_kr"
INSTAGRAM_URL = "https://www.instagram.com/freestorage_kr/"
DEALS_URL = "https://apthink-cyber.github.io/deals/"
PARTNERS_ID = "AF5328756"
TARGET = 150000
# --------------------------------------------------------------------------- schedule
#
# 2026-12-27 개편으로 하루 6회차가 3+3(이슈 07:30·14:30·20:00 / 쿠팡 11:00·17:30·22:30)에서
# 새 5+1 시간표로 바뀌었다.
#   살림·절약·생활꿀팁 5편 : YT 07:30·11:00·14:30·17:30·22:00 (TH +8분 · IG +12분)
#   쿠팡 꿀템 집중 1편    : YT 19:30 (TH 19:50 · IG 19:54)
# 과거 날짜(개편 전 기록)는 구 3+3 슬롯 그대로 보여 주도록 날짜 기준으로 분기한다.
SCHEDULE_CUTOVER_DATE = "2026-12-27"

SCHEDULE = {"issue": ["07:30", "11:00", "14:30", "17:30", "22:00"], "coupang": ["19:30"]}
SLOTS_META = [
    {"slot": "07:30", "kind": "issue", "kindLabel": "살림", "label": "절약·생활비", "yt": "07:30", "th": "07:38", "ig": "07:42"},
    {"slot": "11:00", "kind": "issue", "kindLabel": "살림", "label": "청소·수납·주방", "yt": "11:00", "th": "11:08", "ig": "11:12"},
    {"slot": "14:30", "kind": "issue", "kindLabel": "살림", "label": "생활꿀팁·팩트체크", "yt": "14:30", "th": "14:38", "ig": "14:42"},
    {"slot": "17:30", "kind": "issue", "kindLabel": "살림", "label": "가성비·다이소·쿠팡템", "yt": "17:30", "th": "17:38", "ig": "17:42"},
    {"slot": "19:30", "kind": "coupang", "kindLabel": "쿠팡", "label": "저녁 쿠팡 꿀템 집중", "yt": "19:30", "th": "19:50", "ig": "19:54"},
    {"slot": "22:00", "kind": "issue", "kindLabel": "살림", "label": "1인가구·자취·주방", "yt": "22:00", "th": "22:08", "ig": "22:12"},
]

# 개편 전(2026-12-26까지) 3+3 시간표 — 과거 날짜 매트릭스 호환용
SCHEDULE_LEGACY = {"issue": ["07:30", "14:30", "20:00"], "coupang": ["11:00", "17:30", "22:30"]}
SLOTS_META_LEGACY = [
    {"slot": "07:30", "kind": "issue", "kindLabel": "이슈", "label": "아침 이슈", "yt": "07:30", "th": "07:38", "ig": "07:42"},
    {"slot": "11:00", "kind": "coupang", "kindLabel": "쿠팡", "label": "오전 쿠팡", "yt": "11:00", "th": "11:20", "ig": "11:24"},
    {"slot": "14:30", "kind": "issue", "kindLabel": "이슈", "label": "오후 이슈", "yt": "14:30", "th": "14:38", "ig": "14:42"},
    {"slot": "17:30", "kind": "coupang", "kindLabel": "쿠팡", "label": "저녁 쿠팡", "yt": "17:30", "th": "17:50", "ig": "17:54"},
    {"slot": "20:00", "kind": "issue", "kindLabel": "이슈", "label": "밤 이슈", "yt": "20:00", "th": "20:08", "ig": "20:12"},
    {"slot": "22:30", "kind": "coupang", "kindLabel": "쿠팡", "label": "야간 쿠팡", "yt": "22:30", "th": "22:50", "ig": "22:54"},
]

# 5+1 살림 5편의 예정 시각(분) — 소셜 발행 시각이 몇 분 밀려도 가까운 회차로 배정한다.
_SALIM_ANCHORS = [(t, int(t.split(":")[0]) * 60 + int(t.split(":")[1])) for t in SCHEDULE["issue"]]
MAX_SHORTS = 40

# 예정 회차보다 일찍(또는 늦게) 발행돼 시각 기준 자동 배정(_slot_for_clock)이 다른 회차와
# 겹치는 영상의 회차를 영상 ID 단위로 고정한다. 예: #37은 12-23 09:59 KST 공개라 자동 배정이
# 11:00(이미 #41)로 가므로, 원래 예정 회차인 야간 쿠팡 22:30으로 둔다.
SLOT_OVERRIDES = {
    "6D0tyo1Q0qs": "22:30",  # #37 쿠첸 더 핏 슬림 전기압력밥솥 10인용 (2026-12-23)
    "0tMSGXXopOU": "22:30",  # #39 홈플래닛 컨벡션 히터 (2026-12-22)
    "LQXzwXbbX8Q": "22:30",  # #47 멋진공간 로보락 S7/S7 Plus 호환 소모품 4종 세트 (2026-12-25)
    "23XpGs2YKY0": "20:00",  # 12/25 20:00 빠진 이슈 보충 — 라면공장 정규직에 6500명 (2026-12-26 08:09 공개)
}

# 공개 시각 기준 자동 배정(_kst_date)이 실제 회차 날짜와 다른 영상(보충 발행)의 날짜를
# 영상 ID 단위로 고정한다. 12/25 20:00 보충 회차는 12-26 08:09 KST에 공개돼 자동 배정이
# 12-26 07:30(이미 12-26 07:30 양치법 편이 있음)과 겹치므로 원래 회차 날짜인 2026-12-25로 둔다.
DATE_OVERRIDES = {
    "23XpGs2YKY0": "2026-12-25",  # 12/25 20:00 빠진 이슈 보충 — 라면공장 정규직에 6500명 (2026-12-26 08:09 공개)
}

NOTES_ISSUE_REL = os.path.join("scheduled-actions", "📰-네이버-첫화면-이슈-쇼츠-매일-업로드", "notes.md")
NOTES_DEAL_REL = os.path.join("scheduled-actions", "🛍️-매일-저녁-쿠팡-꿀템-쇼츠-업로드", "notes.md")
NOTES_TH_ISSUE_REL = os.path.join("scheduled-actions", "🧵-쓰레드-네이버-이슈-매일-발행", "notes.md")
NOTES_TH_DEAL_REL = os.path.join("scheduled-actions", "🧵-쓰레드-쿠팡-꿀템-매일-발행", "notes.md")
NOTES_IG_ISSUE_REL = os.path.join("scheduled-actions", "📸-인스타-네이버-이슈-매일-발행", "notes.md")
NOTES_IG_DEAL_REL = os.path.join("scheduled-actions", "📸-인스타-쿠팡-꿀템-매일-발행", "notes.md")

VID_RE = re.compile(r"youtube\.com/shorts/([A-Za-z0-9_-]{11})")
TH_RE = re.compile(r"https://www\.threads\.(?:com|net)/@freestorage_kr/post/([A-Za-z0-9_-]+)")
IG_RE = re.compile(r"https://www\.instagram\.com/(?:p|reel|reels)/([A-Za-z0-9_-]+)/?")
EP_RE = re.compile(r"#\s*(\d{1,3})\b")
DATE_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})")
TIME_RE = re.compile(r"(\d{1,2}):(\d{2})")
DATE_TIME_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})")
DEAD_RE = re.compile(r"(삭제됨|404|무효)")


# --------------------------------------------------------------------------- paths


def _workspace(explicit=None):
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        explicit or "",
        os.environ.get("SPB_WORKSPACE") or "",
        "/workspace",
        os.path.dirname(here),
        os.getcwd(),
    ]
    for c in candidates:
        if c and os.path.exists(os.path.join(c, "deals", "products.json")):
            return os.path.abspath(c)
    if explicit:
        return os.path.abspath(explicit)
    return "/workspace"


# --------------------------------------------------------------------------- rss


def _read_cache(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("entries"), list) and data["entries"]:
            return data
    except Exception:
        pass
    return None


def _write_cache(path, entries):
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "entries": entries}, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        pass


def _fetch_rss():
    req = urllib.request.Request(
        FEED_URL,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
            ),
            "Accept": "application/atom+xml,application/xml,text/xml",
        },
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        raw = resp.read()
    root = ET.fromstring(raw)
    ns = {
        "a": "http://www.w3.org/2005/Atom",
        "yt": "http://www.youtube.com/xml/schemas/2015",
    }
    out = []
    for entry in root.findall("a:entry", ns):
        vid = (entry.findtext("yt:videoId", default="", namespaces=ns) or "").strip()
        if not vid:
            continue
        title = (entry.findtext("a:title", default="", namespaces=ns) or "").strip()
        published = (entry.findtext("a:published", default="", namespaces=ns) or "").strip()
        link = ""
        for ln in entry.findall("a:link", ns):
            if ln.get("rel") == "alternate" and ln.get("href"):
                link = ln.get("href")
                break
        if not link:
            link = "https://youtube.com/shorts/%s" % vid
        out.append({"id": vid, "title": title, "published": published, "link": link})
    return out


def _fallback_caches(ws, out_dir, extra=None):
    """RSS 캐시 후보: 지정 경로 → 작업 폴더 → 미니앱 데이터 폴더(.mini-apps/*/rss_cache.json)."""
    cands = []
    if extra:
        cands.append(extra)
    cands.append(os.path.join(out_dir, ".rss_cache.json"))
    env_cache = os.environ.get("SPB_RSS_CACHE")
    if env_cache:
        cands.append(env_cache)
    cands.extend(sorted(glob.glob(os.path.join(ws, ".mini-apps", "*", "rss_cache.json"))))
    best = None
    for p in cands:
        d = _read_cache(p)
        if not d:
            continue
        if best is None or float(d.get("ts") or 0) > float(best[1].get("ts") or 0):
            best = (p, d)
    return best


def _rss_entries(ws, out_dir, cache_arg=None, ttl=RSS_TTL, live=True):
    """살아 있는 캐시가 있으면 쓰고, 아니면 RSS를 받아(out/.rss_cache.json에 갱신), 실패하면 캐시로 대체."""
    own_cache = os.path.join(out_dir, ".rss_cache.json")
    best = _fallback_caches(ws, out_dir, cache_arg)
    if best:
        p, d = best
        if ttl and (time.time() - float(d.get("ts") or 0)) < ttl:
            return d["entries"]
    if live:
        try:
            entries = _fetch_rss()
            if entries:
                _write_cache(own_cache, entries)
                return entries
        except Exception as e:  # noqa: BLE001
            print("[warn] YouTube RSS 실패(%s) → 캐시로 대체" % e, file=sys.stderr)
    if best:
        return best[1]["entries"]
    return []


# --------------------------------------------------------------------------- notes


def _clean(text):
    s = (text or "").replace("**", "").replace("`", "").strip()
    return re.sub(r"\s+", " ", s)


def _slots_meta_for_date(date):
    """개편일(2026-12-27)부터는 5+1, 그 전 날짜는 구 3+3 슬롯 구성을 쓴다."""
    return SLOTS_META if (date or "") >= SCHEDULE_CUTOVER_DATE else SLOTS_META_LEGACY


def _slot_for_clock(kind, clock, date=None):
    if not clock:
        return None
    try:
        hh = int(clock.split(":")[0])
        mm = int(clock.split(":")[1])
    except Exception:
        return None
    if date is not None and date < SCHEDULE_CUTOVER_DATE:
        # 구 3+3 시간표(2026-12-26까지)
        if kind == "issue":
            if hh < 11:
                return "07:30"
            if hh < 18:
                return "14:30"
            return "20:00"
        if kind == "coupang":
            if hh < 14:
                return "11:00"
            if hh < 20:
                return "17:30"
            return "22:30"
        return None
    # 새 5+1 시간표(2026-12-27부터): 살림 5편(07:30·11:00·14:30·17:30·22:00) + 쿠팡 1편(19:30)
    if kind == "coupang":
        return "19:30"
    if kind == "issue":
        cur = hh * 60 + mm
        best_slot, best_gap = None, None
        for slot, anchor in _SALIM_ANCHORS:
            gap = abs(cur - anchor)
            if best_gap is None or gap < best_gap:
                best_slot, best_gap = slot, gap
        return best_slot
    return None


def _parse_notes(path, kind):
    records = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except Exception:
        return records

    for line in text.splitlines():
        if "youtube.com/shorts/" not in line:
            continue
        cells = [c.strip() for c in line.split("|")]
        if line.strip().startswith("|") and len(cells) > 2:
            cells = cells[1:-1]
        url_idx = next((i for i, c in enumerate(cells) if "youtube.com/shorts/" in c), None)
        if url_idx is None:
            continue
        url_cell = cells[url_idx]
        match = VID_RE.search(url_cell)
        if not match:
            continue
        vid = match.group(1)
        if DEAD_RE.search(url_cell[match.end(): match.end() + 60]):
            continue
        if url_idx + 1 < len(cells) and DEAD_RE.search(_clean(cells[url_idx + 1])[:40]):
            continue

        date = None
        clock = None
        for cell in cells[:url_idx]:
            dm = DATE_RE.search(cell)
            if dm:
                date = dm.group(1)
                tm = TIME_RE.search(cell[dm.end():])
                if tm and int(tm.group(1)) < 24:
                    clock = "%02d:%s" % (int(tm.group(1)), tm.group(2))
                break
        if not clock:
            dtm = DATE_TIME_RE.search(url_cell)
            if dtm and date and dtm.group(1) == date and int(dtm.group(2)) < 24:
                clock = "%02d:%s" % (int(dtm.group(2)), dtm.group(3))

        rec = records.get(vid) or {
            "kind": kind,
            "date": None,
            "clock": None,
            "title": "",
            "ep": None,
            "product": None,
        }
        rec["kind"] = rec.get("kind") or kind
        if date and not rec.get("date"):
            rec["date"] = date
            rec["clock"] = clock

        if kind == "issue" and url_idx >= 3:
            title = _clean(cells[url_idx - 1])
            title = re.sub(r"\s*#Shorts\s*$", "", title).strip()
            if title and not rec.get("title"):
                rec["title"] = title
        elif kind == "coupang":
            j = url_idx - 1
            while j >= 0 and cells[j].startswith("http"):
                j -= 1
            if j >= 0:
                product = _clean(cells[j])
                if product and not rec.get("product"):
                    rec["product"] = product
            for k in range(max(0, url_idx - 4), url_idx):
                m_ep = EP_RE.search(cells[k])
                if m_ep and not rec.get("ep"):
                    rec["ep"] = m_ep.group(1)
                    break

        records[vid] = rec
    return records


def _parse_social_table(path, platform, kind):
    """쓰레드/인스타 notes.md의 '## 발행 목록' 표를 파싱한다."""
    rows = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except Exception:
        return rows

    in_list = False
    url_re = TH_RE if platform == "threads" else IG_RE
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("## 발행 목록"):
            in_list = True
            continue
        if in_list and s.startswith("## "):
            break
        if not in_list or not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.split("|")][1:-1]
        if len(cells) < 3:
            continue
        date_cell = cells[0]
        dm = DATE_RE.search(date_cell)
        if not dm:
            continue
        date = dm.group(1)
        tm = TIME_RE.search(date_cell[dm.end():])
        clock = ("%02d:%s" % (int(tm.group(1)), tm.group(2))) if (tm and int(tm.group(1)) < 24) else None

        joined = " | ".join(cells)
        m_urls = list(url_re.finditer(joined))
        if not m_urls:
            continue
        post_url = m_urls[0].group(0)
        reply_url = m_urls[1].group(0) if (platform == "threads" and len(m_urls) > 1) else None
        if platform == "instagram" and not post_url.endswith("/"):
            post_url += "/"

        vid_m = VID_RE.search(joined)
        vid = vid_m.group(1) if vid_m else None

        ep_m = EP_RE.search(date_cell) or EP_RE.search(cells[1])
        ep = ep_m.group(1) if ep_m else None

        slot = _slot_for_clock(kind, clock, date)
        is_backfill = "백필" in date_cell or "인기편" in date_cell
        rows.append({
            "platform": platform,
            "kind": kind,
            "date": date,
            "clock": clock,
            "slot": None if is_backfill else slot,
            "ep": ep,
            "vid": vid,
            "url": post_url,
            "reply_url": reply_url,
            "subject": _clean(cells[1])[:90],
        })
    return rows


# --------------------------------------------------------------------------- deals


def _products(products_path, images_dir):
    try:
        with open(products_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return [], None
    prods = data.get("products") or []
    out = []
    for p in prods:
        pid = p.get("id")
        if not isinstance(pid, int):
            continue
        reason = _clean(p.get("reason") or "")
        img_name = "p%d.jpg" % pid
        image_rel = None
        if os.path.exists(os.path.join(images_dir, img_name)):
            image_rel = "images/" + img_name
        elif isinstance(p.get("image"), str) and p["image"].strip():
            image_rel = "images/" + os.path.basename(p["image"].strip())
        out.append(
            {
                "id": pid,
                "name": _clean(p.get("name") or "")[:110],
                "point": _clean(p.get("point") or "")[:60],
                "category": _clean(p.get("category") or "기타")[:20],
                "price": p.get("price") if isinstance(p.get("price"), int) else None,
                "listPrice": p.get("listPrice") if isinstance(p.get("listPrice"), int) else None,
                "discount": p.get("discount") if isinstance(p.get("discount"), int) else None,
                "url": (p.get("url") or "").strip(),
                "updated": (p.get("updated") or data.get("updated") or "").strip(),
                "reason": reason[:150],
                "image": image_rel,
            }
        )
    out.sort(key=lambda x: x["id"], reverse=True)
    return out, (data.get("updated") or "")[:10]


# --------------------------------------------------------------------------- payload


def _epoch(iso):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def _kst_date(iso):
    try:
        dt = datetime.fromisoformat((iso or "").replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt.astimezone(KST).strftime("%Y-%m-%d")
    except Exception:
        return (iso or "")[:10]


def _kst_clock(iso):
    try:
        dt = datetime.fromisoformat((iso or "").replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt.astimezone(KST).strftime("%H:%M")
    except Exception:
        return None


def _build_shorts_and_social(ws, rss):
    records = {}
    for kind, rel in (("issue", NOTES_ISSUE_REL), ("coupang", NOTES_DEAL_REL)):
        for vid, rec in _parse_notes(os.path.join(ws, rel), kind).items():
            if vid not in records:
                records[vid] = rec

    for entry in rss:
        rec = dict(records.get(entry["id"]) or {})
        rec.setdefault("kind", None)
        rec.setdefault("title", "")
        rec.setdefault("product", None)
        rec.setdefault("ep", None)
        if entry.get("title"):
            rec["title"] = entry["title"]
        rec["published"] = entry.get("published") or ""
        rec["link"] = entry.get("link") or ""
        records[entry["id"]] = rec

    th_rows = (
        _parse_social_table(os.path.join(ws, NOTES_TH_ISSUE_REL), "threads", "issue")
        + _parse_social_table(os.path.join(ws, NOTES_TH_DEAL_REL), "threads", "coupang")
    )
    ig_rows = (
        _parse_social_table(os.path.join(ws, NOTES_IG_ISSUE_REL), "instagram", "issue")
        + _parse_social_table(os.path.join(ws, NOTES_IG_DEAL_REL), "instagram", "coupang")
    )

    th_by_vid = {r["vid"]: r for r in th_rows if r.get("vid")}
    ig_by_vid = {r["vid"]: r for r in ig_rows if r.get("vid")}
    th_by_ep = {r["ep"]: r for r in th_rows if r.get("ep")}
    ig_by_ep = {r["ep"]: r for r in ig_rows if r.get("ep")}
    th_by_slot = {(r["date"], r["slot"]): r for r in th_rows if r.get("slot")}
    ig_by_slot = {(r["date"], r["slot"]): r for r in ig_rows if r.get("slot")}

    shorts = []
    seen = set()
    for vid, rec in records.items():
        if vid in seen:
            continue
        published = rec.get("published") or ""
        if not published:
            date = rec.get("date")
            if not date:
                continue
            published = "%sT%s:00+09:00" % (date, rec.get("clock") or "12:00")
        title = (rec.get("title") or rec.get("product") or "").strip()
        if not title:
            continue
        kind = rec.get("kind") or ("coupang" if rec.get("product") else "issue")
        kdate = DATE_OVERRIDES.get(vid) or _kst_date(published)
        kclock = _kst_clock(published) or rec.get("clock")
        kslot = SLOT_OVERRIDES.get(vid) or _slot_for_clock(kind, kclock, kdate)
        ep = str(rec["ep"]) if rec.get("ep") else None

        th_match = th_by_vid.get(vid) or (ep and th_by_ep.get(ep)) or (kslot and th_by_slot.get((kdate, kslot)))
        ig_match = ig_by_vid.get(vid) or (ep and ig_by_ep.get(ep)) or (kslot and ig_by_slot.get((kdate, kslot)))

        item = {
            "id": vid,
            "title": re.sub(r"\s*#Shorts\s*$", "", title).strip()[:140],
            "kind": kind,
            "published": published,
            "date": kdate,
            "slot": kslot,
            "link": rec.get("link") or ("https://youtube.com/shorts/%s" % vid),
        }
        if kind == "coupang":
            if ep:
                item["ep"] = ep
            if rec.get("product"):
                item["product"] = rec["product"][:90]
        if not rec.get("published"):
            item["approx"] = True
        if th_match:
            item["threads_url"] = th_match["url"]
            if th_match.get("reply_url"):
                item["threads_reply_url"] = th_match["reply_url"]
        if ig_match:
            item["instagram_url"] = ig_match["url"]
        shorts.append(item)
        seen.add(vid)

    shorts.sort(key=lambda s: (_epoch(s["published"]), s["id"]), reverse=True)
    if len(shorts) > MAX_SHORTS:
        cut_date = _kst_date(shorts[MAX_SHORTS - 1]["published"])
        keep = MAX_SHORTS
        while keep < len(shorts) and _kst_date(shorts[keep]["published"]) == cut_date:
            keep += 1
        shorts = shorts[:keep]

    return shorts, th_rows, ig_rows


WEEKDAYS_KO = ["월", "화", "수", "목", "금", "토", "일"]


def _weekday_ko(date):
    try:
        return WEEKDAYS_KO[datetime.strptime(date, "%Y-%m-%d").weekday()]
    except Exception:
        return ""


def _daily_matrix(shorts, th_rows, ig_rows, now=None):
    """모든 날짜(최신순)별 6개 회차 × YT/TH/IG 발행 현황을 만든다."""
    today = (now or datetime.now(KST)).astimezone(KST).strftime("%Y-%m-%d")

    dates = {today}
    for s in shorts:
        if s.get("date"):
            dates.add(s["date"])
    for r in th_rows + ig_rows:
        if r.get("date"):
            dates.add(r["date"])
    dates = sorted((d for d in dates if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d)), reverse=True)

    yt_by = {}
    for s in shorts:
        if s.get("date") and s.get("slot"):
            yt_by.setdefault((s["date"], s["slot"]), s)
    th_by = {}
    for r in th_rows:
        if r.get("date") and r.get("slot"):
            th_by.setdefault((r["date"], r["slot"]), r)
    ig_by = {}
    for r in ig_rows:
        if r.get("date") and r.get("slot"):
            ig_by.setdefault((r["date"], r["slot"]), r)

    daily = []
    for d in dates:
        matrix = []
        yt_done = th_done = ig_done = complete_slots = 0
        for meta in _slots_meta_for_date(d):
            sl = meta["slot"]
            yt = yt_by.get((d, sl))
            th = th_by.get((d, sl))
            ig = ig_by.get((d, sl))
            # 쇼츠에 매칭된 링크를 우선하고, 없으면 같은 날짜·회차의 소셜 기록을 쓴다.
            th_url = (yt.get("threads_url") if yt else None) or (th.get("url") if th else None)
            ig_url = (yt.get("instagram_url") if yt else None) or (ig.get("url") if ig else None)
            yt_obj = {
                "done": bool(yt),
                "url": yt["link"] if yt else None,
                "title": yt["title"] if yt else None,
                "ep": yt.get("ep") if yt else None,
                "id": yt["id"] if yt else None,
            }
            th_obj = {"done": bool(th_url), "url": th_url}
            ig_obj = {"done": bool(ig_url), "url": ig_url}
            if yt_obj["done"]:
                yt_done += 1
            if th_obj["done"]:
                th_done += 1
            if ig_obj["done"]:
                ig_done += 1
            if yt_obj["done"] and th_obj["done"] and ig_obj["done"]:
                complete_slots += 1
            matrix.append({
                "slot": sl,
                "kind": meta["kind"],
                "kindLabel": meta.get("kindLabel") or ("쿠팡" if meta["kind"] == "coupang" else "이슈"),
                "label": meta["label"],
                "times": {"yt": meta["yt"], "th": meta["th"], "ig": meta["ig"]},
                "yt": yt_obj,
                "th": th_obj,
                "ig": ig_obj,
            })
        daily.append({
            "date": d,
            "weekday": _weekday_ko(d),
            "is_today": d == today,
            "yt_done": yt_done,
            "th_done": th_done,
            "ig_done": ig_done,
            "complete_slots": complete_slots,
            "missing": 18 - (yt_done + th_done + ig_done),
            "slots": matrix,
        })
    return today, daily


def _today_matrix(shorts, th_rows, ig_rows, now=None):
    today, daily = _daily_matrix(shorts, th_rows, ig_rows, now=now)
    for entry in daily:
        if entry["date"] == today:
            return today, entry["slots"]
    return today, []


def _partners_snapshot(out_dir):
    default = {
        "as_of": "2026-12-19",
        "clicks": 38,
        "orders": 0,
        "sales": 0,
        "commission": 0,
        "cvr": 0.0,
        "source": "사용자 캡처(12-19, ~12/18 집계)",
    }
    try:
        with open(os.path.join(out_dir, "partners_snapshot.json"), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            default.update(d)
    except Exception:
        pass
    return default


def build_payload(ws, out_dir, rss):
    shorts, th_rows, ig_rows = _build_shorts_and_social(ws, rss)
    deals, deals_updated = _products(
        os.path.join(ws, "deals", "products.json"), os.path.join(ws, "deals", "images")
    )
    today, daily = _daily_matrix(shorts, th_rows, ig_rows)
    today_entry = next((e for e in daily if e["date"] == today), None)
    matrix = today_entry["slots"] if today_entry else []

    issue = sum(1 for s in shorts if s["kind"] == "issue")
    coupang = sum(1 for s in shorts if s["kind"] == "coupang")
    today_yt = today_entry["yt_done"] if today_entry else 0
    today_th = today_entry["th_done"] if today_entry else 0
    today_ig = today_entry["ig_done"] if today_entry else 0

    summary = {
        "shorts_total": len(shorts),
        "shorts_issue": issue,
        "shorts_coupang": coupang,
        "th_total": len(th_rows),
        "ig_total": len(ig_rows),
        "today": today,
        "today_yt": today_yt,
        "today_th": today_th,
        "today_ig": today_ig,
        "deals_count": len(deals),
        "deals_latest": deals[0]["id"] if deals else None,
        "deals_updated": deals_updated,
        "last_published": shorts[0]["published"] if shorts else None,
        "channel": "프리스토리지",
        "channel_url": CHANNEL_URL,
        "threads_url": THREADS_URL,
        "instagram_url": INSTAGRAM_URL,
        "deals_url": DEALS_URL,
        "partners_id": PARTNERS_ID,
        "target": TARGET,
        "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
    }
    return {
        "shorts": shorts,
        "today_matrix": matrix,
        "daily_status": daily,
        "deals": deals,
        "schedule": SCHEDULE,
        "schedule_legacy": SCHEDULE_LEGACY,
        "schedule_cutover": SCHEDULE_CUTOVER_DATE,
        "partners": _partners_snapshot(out_dir),
        "summary": summary,
    }


def _normalize_benchmark_urls(b, platform):
    """벤치마킹 채널의 url을 점검·보정한다(빌드 때마다 실행).

    - 절대 https 주소는 그대로 두고, //·상대경로는 https:// 를 붙인다.
    - Threads는 threads.net → threads.com 으로 통일한다.
    - url이 없거나 비었으면 handle로 플랫폼 기본 주소를 채운다.
    - 보정한 건수가 있으면 빌드 로그에 남긴다(원본 JSON 파일은 건드리지 않는다).
    """
    if not isinstance(b, dict) or not isinstance(b.get("channels"), list):
        return b
    prefix = {
        "youtube": "https://www.youtube.com/@",
        "instagram": "https://www.instagram.com/",
        "threads": "https://www.threads.com/@",
    }.get(platform, "https://")
    fixed = 0
    for c in b["channels"]:
        if not isinstance(c, dict):
            continue
        raw = c.get("url") if isinstance(c.get("url"), str) else ""
        u = raw.strip()
        if u.startswith("//"):
            u = "https:" + u
        if u and not re.match(r"^https?://", u, re.I):
            u = "https://" + u.lstrip("/")
        if platform == "threads":
            u = re.sub(r"^https?://(www\.)?threads\.net/", "https://www.threads.com/", u, flags=re.I)
        if not re.match(r"^https?://", u, re.I):
            h = str(c.get("handle") or "").strip().lstrip("@")
            if h:
                enc = urllib.parse.quote(h, safe="._-")
                u = prefix + enc + ("/" if platform == "instagram" else "")
            else:
                u = ""
        if u != raw:
            c["url"] = u or None
            fixed += 1
    if fixed:
        print("benchmark %s: url %d건 보정" % (platform, fixed))
    return b


def _load_benchmark(out_dir):
    """벤치마킹 TOP 100 데이터를 보존해 data.json에 싣는다.

    원본은 같은 폴더의 benchmark_top100.json(수동 큐레이션 파일).
    이 파일이 없으면 기존 data.json에 들어 있던 benchmark를 그대로 유지한다.
    (매일 쇼츠 루틴이 build_data.py를 다시 돌려도 TOP 100 데이터가 날아가지 않게 함)
    """
    src = os.path.join(out_dir, "benchmark_top100.json")
    if os.path.exists(src):
        try:
            with open(src, encoding="utf-8") as f:
                b = json.load(f)
            if isinstance(b, dict) and isinstance(b.get("channels"), list):
                return _normalize_benchmark_urls(b, "youtube")
        except Exception as e:
            print("benchmark: 파일을 읽지 못해 기존 data.json 값으로 대체합니다 (%s)" % e)
    data_path = os.path.join(out_dir, "data.json")
    if os.path.exists(data_path):
        try:
            with open(data_path, encoding="utf-8") as f:
                old = json.load(f)
            if isinstance(old, dict) and isinstance(old.get("benchmark"), dict):
                return old["benchmark"]
        except Exception:
            pass
    return None


def _load_benchmark_channel(out_dir, filename):
    """채널별 벤치마킹 JSON(Instagram·Threads)을 읽는다. 없으면 None."""
    platform = "instagram" if "instagram" in filename else ("threads" if "threads" in filename else "")
    src = os.path.join(out_dir, filename)
    if os.path.exists(src):
        try:
            with open(src, encoding="utf-8") as f:
                b = json.load(f)
            if isinstance(b, dict) and isinstance(b.get("channels"), list):
                return _normalize_benchmark_urls(b, platform) if platform else b
        except Exception as e:
            print("benchmark %s: 파일을 읽지 못했습니다 (%s)" % (filename, e))
    return None


def copy_images(ws, out_dir):
    src = os.path.join(ws, "deals", "images")
    dst = os.path.join(out_dir, "images")
    os.makedirs(dst, exist_ok=True)
    n = 0
    for name in sorted(os.listdir(src)):
        if not name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            continue
        target = os.path.join(dst, name)
        if (not os.path.exists(target)) or os.path.getmtime(os.path.join(src, name)) > os.path.getmtime(target):
            shutil.copy2(os.path.join(src, name), target)
        n += 1
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description="프리스토리지 3채널 보드 data.json 빌더")
    ap.add_argument("--workspace", default=None, help="deals/ 와 scheduled-actions/ 가 있는 폴더 (기본 /workspace)")
    ap.add_argument("--out", default=os.path.dirname(os.path.abspath(__file__)), help="출력 폴더 (기본: 이 스크립트가 있는 폴더)")
    ap.add_argument("--rss-cache", default=None, help="대체 RSS 캐시 파일 경로")
    ap.add_argument("--no-rss", action="store_true", help="YouTube RSS를 새로 받지 않고 캐시만 사용")
    args = ap.parse_args(argv)

    ws = _workspace(args.workspace)
    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)

    rss = _rss_entries(ws, out_dir, cache_arg=args.rss_cache, live=not args.no_rss)
    payload = build_payload(ws, out_dir, rss)
    bench = _load_benchmark(out_dir)
    if bench is not None:
        payload["benchmark"] = bench
    bench_ig = _load_benchmark_channel(out_dir, "benchmark_instagram.json")
    bench_th = _load_benchmark_channel(out_dir, "benchmark_threads.json")
    channels_bm = {}
    if bench is not None:
        channels_bm["youtube"] = bench
    if bench_ig is not None:
        channels_bm["instagram"] = bench_ig
    if bench_th is not None:
        channels_bm["threads"] = bench_th
    if channels_bm:
        # 하위 호환: data.benchmark = YouTube TOP 100 유지, data.benchmark_channels = {youtube, instagram, threads}
        payload["benchmark_channels"] = channels_bm
    n_img = copy_images(ws, out_dir)

    data_path = os.path.join(out_dir, "data.json")
    tmp = data_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, data_path)

    s = payload["summary"]
    print("workspace : %s" % ws)
    print("out       : %s" % out_dir)
    print("rss       : %d entries" % len(rss))
    print("shorts    : %d (issue %d / coupang %d) · threads %d · instagram %d" % (
        s["shorts_total"], s["shorts_issue"], s["shorts_coupang"], s["th_total"], s["ig_total"]))
    print("today     : %s · YT %d/6 · TH %d/6 · IG %d/6" % (s["today"], s["today_yt"], s["today_th"], s["today_ig"]))
    for e in payload.get("daily_status", []):
        print("daily     : %s (%s) · YT %d/6 · TH %d/6 · IG %d/6%s" % (
            e["date"], e["weekday"], e["yt_done"], e["th_done"], e["ig_done"], " · today" if e["is_today"] else ""))
    print("deals     : %d (latest #%s, updated %s) · images %d" % (s["deals_count"], s["deals_latest"], s["deals_updated"], n_img))
    if bench is not None:
        print("benchmark : %d channels · %d categories · verified %s" % (
            len(bench.get("channels", [])), len(bench.get("categories", [])), bench.get("verified_at")))
    else:
        print("benchmark : (없음)")
    for key in ("instagram", "threads"):
        bm = channels_bm.get(key)
        if bm is not None:
            print("benchmark %s: %d channels · %d categories · verified %s" % (
                key, len(bm.get("channels", [])), len(bm.get("categories", [])), bm.get("verified_at")))
        else:
            print("benchmark %s: (없음)" % key)
    print("data.json : %s (%d bytes)" % (data_path, os.path.getsize(data_path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
