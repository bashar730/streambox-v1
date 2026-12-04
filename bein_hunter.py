import urllib.request, urllib.parse, re, html, json, os, ssl, subprocess, time, base64

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SOURCE_FILE = os.path.join(BASE_DIR, "source.json")

VLC_UA = "VLC/3.0.18 LibVLC/3.0.18"
CHROME_UA = "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36"
CTX = ssl._create_unverified_context()

# أضف هنا أي موقع يستخدم قالب AlbaPlayer لتجميع السيرفرات منه تلقائياً
ALBA_SITES = [
    {"name": "يلا شوت", "base": "https://new.yallashootstream.com", "path": "albaplayer/sports-{n}/", "range": range(1, 10)},
    {"name": "مكورة", "base": "https://w9.mkooraa.com", "path": "sport-hd{n}/", "range": range(1, 10)},
    {"name": "سبورت إف سي", "base": "https://m2.sportfc.net", "path": "albaplayer/be-{n}/", "range": range(1, 10)},
]

TG_CHANNELS = ["iptv270", "m3u_free_iptv"]
GITHUB_M3US = [
    "https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/International-Playlist.m3u",
]

FOREIGN_RE = re.compile(
    r"\b(xtra|usa|us|esp|es|fr|france|tr|turk|turkey|de|uk|en|english|au|aus|nz|asia|indo|malay|thai|hk|pl|pt|it|br|nl|se|no|dk)\b",
    re.I,
)
BAD_URL_RE = re.compile(r"(xtra|amagi|localnow|pluto\.tv|rakuten|plex\.tv|samsung)", re.I)
Q_RANK = {"LOW": 0, "SD": 1, "HD": 2, "": 3, "FHD": 4, "HEVC": 5, "4K": 6, "UHD": 6}

def fetch(url, timeout=8, max_bytes=None, headers=None):
    hdrs = headers or {"User-Agent": VLC_UA}
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        data = r.read(max_bytes) if max_bytes else r.read()
        return data.decode("utf-8", "ignore")

def try_b64(s):
    s = s.strip()
    pad = "=" * ((4 - len(s) % 4) % 4)
    for fn in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            out = fn(s + pad).decode("utf-8", "ignore")
            if "http" in out or "m3u8" in out:
                return out
        except Exception:
            pass
    return None

def extract_alba_urls(txt):
    found = []
    def push(u):
        u = u.strip().rstrip(".,;)]'\"\\")
        if u.startswith("http") and ".m3u8" in u.lower() and u not in found:
            found.append(u)

    for attr in ("data-src", "data-sources", "data-link"):
        for m in re.findall(rf'{attr}=["\']([^"\']+)["\']', txt, re.I):
            raw = html.unescape(m).replace("\\/", "/")
            dec = try_b64(raw)
            blob = dec if dec else raw
            for u in re.findall(r"https?://[^\s\"'<>\\,]+", blob):
                push(u)

    for b in set(re.findall(r"aHR0c[A-Za-z0-9+/=_-]{10,}", txt)):
        dec = try_b64(b)
        if dec:
            for u in re.findall(r"https?://[^\s\"'<>\\,]+", dec):
                push(u)

    for u in re.findall(r"https?://[^\s\"'<>\\,]+\.m3u8[^\s\"'<>\\,]*", txt):
        push(u)

    return found

def normalize_bein(raw_name, require_ar=False):
    low = raw_name.strip().lower()
    if "bein" not in low or "sport" not in low or FOREIGN_RE.search(low):
        return None
    is_ar = bool(re.search(r"\b(ar|arabic|mena)\b|عرب", low))
    if require_ar and not is_ar:
        return None

    qm = re.search(r"\b(4k|uhd|fhd|hd|sd|low|hevc)\b", low)
    q = qm.group(1).upper() if qm else ""

    m_prem = re.search(r"premium\s*(\d+)", low)
    if m_prem and 1 <= int(m_prem.group(1)) <= 3:
        n = int(m_prem.group(1))
        return (f"auto_bein_prem_{n}", f"beIN Sports Premium {n}", q, 20 + n)

    m_max = re.search(r"max\s*(\d+)", low)
    if m_max and 1 <= int(m_max.group(1)) <= 4:
        n = int(m_max.group(1))
        return (f"auto_bein_max_{n}", f"beIN Sports Max {n}", q, 30 + n)

    if "news" in low or "اخبار" in low or "إخبار" in low:
        return ("auto_bein_news", "beIN Sports News", q, 40)

    m_num = re.search(r"sports?\s*(?:hd|sd|fhd|4k|ar)?\s*(\d+)", low)
    if m_num and 1 <= int(m_num.group(1)) <= 9:
        n = int(m_num.group(1))
        return (f"auto_bein_{n}", f"beIN Sports {n}", q, n)

    return None

def add_server(bucket, key, title, order, url, tier, quality="", tag="", ms=999, logo="", headers=None):
    if BAD_URL_RE.search(url):
        return
    if key not in bucket:
        bucket[key] = {"id": key, "name": title, "order": order, "logo": logo, "raw": [], "urls": set()}
    if not bucket[key]["logo"] and logo.startswith("http"):
        bucket[key]["logo"] = logo
    if url in bucket[key]["urls"]:
        return
    bucket[key]["urls"].add(url)
    qr = Q_RANK.get(quality, 3)
    hdrs = headers or {"User-Agent": VLC_UA}
    bucket[key]["raw"].append(((tier, qr, ms), quality, tag, url, hdrs))

def hunt_albaplayer(bucket):
    for site in ALBA_SITES:
        base = site["base"].rstrip("/")
        page_hdrs = {"User-Agent": CHROME_UA, "Referer": base + "/"}
        for n in site["range"]:
            candidates = []
            seen_c = set()
            iframe_urls = []
            for serv in (1, 2, 3):
                page_url = f"{base}/{site['path'].format(n=n)}?serv={serv}"
                try:
                    txt = fetch(page_url, timeout=7, headers=page_hdrs)
                    for u in extract_alba_urls(txt):
                        if u not in seen_c:
                            seen_c.add(u)
                            candidates.append((u, base))
                    for ifr in re.findall(r'<iframe[^>]+src=["\']([^"\']+)["\']', txt, re.I):
                        if "albaplayer" in ifr.lower() and ifr.startswith("http"):
                            clean_ifr = ifr.split("?")[0]
                            if clean_ifr not in iframe_urls:
                                iframe_urls.append(clean_ifr)
                    if serv == 1 and "serv=2" not in txt:
                        break
                except Exception:
                    if serv == 1:
                        break

            for ifr_url in iframe_urls[:2]:
                p = urllib.parse.urlparse(ifr_url)
                ifr_origin = f"{p.scheme}://{p.netloc}"
                for serv in (1, 2, 3):
                    try:
                        itxt = fetch(f"{ifr_url}?serv={serv}", timeout=7, headers={"User-Agent": CHROME_UA, "Referer": base + "/"})
                        for u in extract_alba_urls(itxt):
                            if u not in seen_c:
                                seen_c.add(u)
                                candidates.append((u, ifr_origin))
                        if serv == 1 and "serv=2" not in itxt:
                            break
                    except Exception:
                        if serv == 1:
                            break

            for link, orig in candidates[:4]:
                stream_hdrs = {"User-Agent": CHROME_UA, "Referer": orig + "/", "Origin": orig}
                live, multi_q, ms = False, False, 999
                for try_orig in (orig, base) if orig != base else (orig,):
                    hdr = {"User-Agent": CHROME_UA, "Referer": try_orig + "/", "Origin": try_orig}
                    try:
                        t0 = time.time()
                        body = fetch(link, timeout=6, max_bytes=2048, headers=hdr)
                        ms = int((time.time() - t0) * 1000)
                        if "#EXTM3U" in body:
                            live = True
                            multi_q = "#EXT-X-STREAM-INF" in body
                            stream_hdrs = hdr
                            break
                    except Exception:
                        pass

                if live and multi_q:
                    tier, tag, status = -1, f"{site['name']} - متعدد الجودات", "MULTI-Q"
                elif live:
                    tier, tag, status = 0, site["name"], "LIVE"
                else:
                    tier, tag, status = 1, f"{site['name']} (جاهز للمباراة)", "STANDBY"

                add_server(
                    bucket,
                    f"auto_bein_{n}",
                    f"beIN Sports {n}",
                    n,
                    link,
                    tier=tier,
                    quality="SD" if multi_q else "",
                    tag=tag,
                    ms=ms,
                    headers=stream_hdrs,
                )
                print(f"[ALBA {status}] {site['name']} | beIN Sports {n} ({ms}ms) -> {link[:60]}")

BEIN_LOGOS = {'auto_bein_1': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-1.png', 'auto_bein_2': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-2.png', 'auto_bein_3': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-3.png', 'auto_bein_4': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-2.png', 'auto_bein_5': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-2.png', 'auto_bein_6': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-6.png', 'auto_bein_7': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-7.png', 'auto_bein_8': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-2.png', 'auto_bein_9': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-2.png'}
BEIN_FALLBACK_LOGO = 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-2.png'
DROP_HOSTS = ("27.124.71.27", "only4.tv", "airmaxproo.com.tr")

AR_CAT_RE = re.compile(r"(\b(?:ar|ara|arabic|mena|qatar|uae|ksa|egypt|arab)\b|عرب|بين|بي\s*[اإ]ن|رياض)", re.I)
NON_AR_RE = re.compile(r"\b(en|eng|english|fr|france|french|tr|turk|turkey|us|usa|uk|es|esp|spain|asia|au|aus|nz|hk|th|thai|id|indo|my|malay|sg|ph|de|it|pt|br|pl|nl|se|no|dk|xtra|latam|espanol)\b", re.I)

def fetch_bytes(url, timeout=4, max_bytes=1024, headers=None):
    hdrs = headers or {"User-Agent": VLC_UA}
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        return r.read(max_bytes)

def is_live_ts(url, timeout=4):
    try:
        raw = fetch_bytes(url, timeout=timeout, max_bytes=564)
        if not raw or len(raw) < 188:
            return False
        head_txt = raw[:120].lstrip().lower()
        if head_txt.startswith((b"<html", b"<!doctype", b"{", b"error")):
            return False
        return (raw[0] == 0x47) or (b"\x47" in raw[:188])
    except Exception:
        return False

BEIN_LOGOS = {'auto_bein_1': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-1.png', 'auto_bein_2': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-2.png', 'auto_bein_3': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-3.png', 'auto_bein_4': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-2.png', 'auto_bein_5': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-2.png', 'auto_bein_6': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-6.png', 'auto_bein_7': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-7.png', 'auto_bein_8': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-2.png', 'auto_bein_9': 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-2.png'}
BEIN_FALLBACK_LOGO = 'https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/logos/bein-sports-2.png'
DROP_HOSTS = ("27.124.71.27", "only4.tv", "airmaxproo.com.tr")

AR_CAT_RE = re.compile(r"(\b(?:ar|ara|arabic|mena|qatar|uae|ksa|egypt|arab)\b|عرب|بين|بي\s*[اإ]ن|رياض)", re.I)
NON_AR_RE = re.compile(r"\b(en|eng|english|fr|france|french|tr|turk|turkey|us|usa|uk|es|esp|spain|asia|au|aus|nz|hk|th|thai|id|indo|my|malay|sg|ph|de|it|pt|br|pl|nl|se|no|dk|xtra|latam|espanol)\b", re.I)

def fetch_bytes(url, timeout=4, max_bytes=1024, headers=None):
    hdrs = headers or {"User-Agent": VLC_UA}
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        return r.read(max_bytes)

def is_live_ts(url, timeout=4):
    try:
        raw = fetch_bytes(url, timeout=timeout, max_bytes=564)
        if not raw or len(raw) < 188:
            return False
        head_txt = raw[:120].lstrip().lower()
        if head_txt.startswith((b"<html", b"<!doctype", b"{", b"error")):
            return False
        return (raw[0] == 0x47) or (b"\x47" in raw[:188])
    except Exception:
        return False

def hunt_telegram(bucket):
    import html as _html
    creds = []
    seen = set()
    for ch in TG_CHANNELS:
        try:
            page = _html.unescape(fetch(f"https://t.me/s/{ch}", timeout=6))
            pat = r'(https?://[^\s"\'<>]+)/get\.php\?[^\s"\'<>]*username=([^&\s"\'<>]+)&[^\s"\'<>]*password=([^&\s"\'<>]+)'
            for m in re.finditer(pat, page, re.I):
                host, user, pw = m.group(1).rstrip("/"), m.group(2), m.group(3)
                k = (host.lower(), user, pw)
                if k not in seen:
                    seen.add(k)
                    creds.append((host, user, pw))
        except Exception as e:
            print(f"[TG] @{ch} error: {e}")

    creds = creds[:18]
    print(f"[TG] Checking {len(creds)} accounts (multi-conn + Arabic only)...")

    active_list = []
    for host, user, pw in creds:
        try:
            api = f"{host}/player_api.php?username={urllib.parse.quote(user)}&password={urllib.parse.quote(pw)}"
            info = json.loads(fetch(api, timeout=2.5)).get("user_info", {})
            if str(info.get("status", "")).lower() != "active":
                continue
            cons = int(info.get("active_cons") or 0)
            mx = int(info.get("max_connections") or 1)
            if mx < 2 or cons >= mx:
                continue
            active_list.append((cons - mx, host, user, pw, cons, mx))
        except Exception:
            pass

    active_list.sort(key=lambda x: x[0])
    print(f"[TG] Active multi-connection accounts: {len(active_list)}")

    live_hosts = 0
    for _, host, user, pw, cons, mx in active_list:
        if live_hosts >= 3:
            break
        try:
            base_api = f"{host}/player_api.php?username={urllib.parse.quote(user)}&password={urllib.parse.quote(pw)}"
            cats = json.loads(fetch(f"{base_api}&action=get_live_categories", timeout=4))
            if not isinstance(cats, list):
                continue

            cat_picks = []
            for c in cats:
                cname = str(c.get("category_name", ""))
                cid = str(c.get("category_id", ""))
                if not cid or NON_AR_RE.search(cname):
                    continue
                low = cname.lower()
                is_ar = bool(AR_CAT_RE.search(cname))
                has_bein = ("bein" in low) or ("بين" in cname) or ("بي ان" in cname) or ("بي إن" in cname)
                if is_ar and has_bein:
                    cat_picks.append((0, cid, cname))
                elif is_ar and ("sport" in low or "رياض" in cname):
                    cat_picks.append((1, cid, cname))
                elif has_bein:
                    cat_picks.append((2, cid, cname))

            cat_picks.sort(key=lambda x: x[0])
            if not cat_picks:
                continue

            matched = []
            seen_sids = set()
            for _, cid, _ in cat_picks[:4]:
                try:
                    streams = json.loads(fetch(f"{base_api}&action=get_live_streams&category_id={urllib.parse.quote(cid)}", timeout=5))
                except Exception:
                    continue
                for s in streams if isinstance(streams, list) else []:
                    sname = str(s.get("name", ""))
                    if NON_AR_RE.search(sname):
                        continue
                    res = normalize_bein(sname, require_ar=False)
                    if not res:
                        continue
                    sid = s.get("stream_id")
                    if sid and sid not in seen_sids:
                        seen_sids.add(sid)
                        matched.append((res, sid))
                if len(matched) >= 12:
                    break

            if not matched:
                continue

            sample_sid = matched[0][1]
            u_q, p_q = urllib.parse.quote(user), urllib.parse.quote(pw)
            m3u8_sample = f"{host}/live/{u_q}/{p_q}/{sample_sid}.m3u8"
            ts_sample = f"{host}/live/{u_q}/{p_q}/{sample_sid}.ts"

            t0 = time.time()
            ext = None
            used_ua = VLC_UA
            for ua_try in (VLC_UA, "IPTVSmartersPro"):
                try:
                    body = fetch(m3u8_sample, timeout=4, max_bytes=300, headers={"User-Agent": ua_try})
                    if "#EXTM3U" in body:
                        ext, used_ua = "m3u8", ua_try
                        break
                except Exception:
                    pass
                try:
                    raw = fetch_bytes(ts_sample, timeout=4, max_bytes=564, headers={"User-Agent": ua_try})
                    head_txt = raw[:120].lstrip().lower() if raw else b""
                    if raw and len(raw) >= 188 and not head_txt.startswith((b"<html", b"<!doctype", b"{", b"error")):
                        if raw[0] == 0x47 or b"\x47" in raw[:188]:
                            ext, used_ua = "ts", ua_try
                            break
                except Exception:
                    pass

            if not ext:
                continue

            ms = int((time.time() - t0) * 1000)
            live_hosts += 1
            tag = f"24/7 عربي {cons}/{mx}" + (" TS" if ext == "ts" else "")
            print(f"[TG AR OK] {host} ({cons}/{mx}, {ext}, {ms}ms) -> {len(matched)} Arabic beIN")
            for (key, title, q, order), sid in matched:
                stream_url = f"{host}/live/{u_q}/{p_q}/{sid}.{ext}"
                add_server(bucket, key, title, order, stream_url, 1, q, tag, ms, BEIN_LOGOS.get(key, BEIN_FALLBACK_LOGO), headers={"User-Agent": used_ua})
        except Exception:
            pass

OFFICIAL_FREE_SPECS = [
    ("auto_free_alkass1", "الكأس 1", "sports", r"\b(al\s*kass|alkass)\b.*(one|1\b)|الكأس\s*1", r"\b(2|3|4|5|6|7|8|shoof)\b"),
    ("auto_free_alkass2", "الكأس 2", "sports", r"\b(al\s*kass|alkass)\b.*(two|2\b)|الكأس\s*2", r"\b(1|3|4|5|6|7|8)\b"),
    ("auto_free_adsports1", "أبوظبي الرياضية 1", "sports", r"(abu\s*dhabi\s*sports?|ad\s*sports?).*\b1\b|أبوظبي\s*الرياضية\s*1", r"\b(2|3|4|asia|premium)\b"),
    ("auto_free_adsports2", "أبوظبي الرياضية 2", "sports", r"(abu\s*dhabi\s*sports?|ad\s*sports?).*\b2\b|أبوظبي\s*الرياضية\s*2", r"\b(1|3|4|asia|premium)\b"),
    ("auto_free_dubaisports1", "دبي الرياضية 1", "sports", r"dubai\s*sports?\s*1\b|دبي\s*الرياضية\s*1", r"\b(2|3|racing)\b"),
    ("auto_free_sharjahsports", "الشارقة الرياضية", "sports", r"sharjah\s*sports?|الشارقة\s*الرياضية", r"\b(2)\b"),
    ("auto_free_ktvsport", "الكويت الرياضية", "sports", r"(kuwait|ktv)\s*sport|الكويت\s*الرياضية", r"\b(plus|2)\b"),
    ("auto_free_omansports", "عُمان الرياضية", "sports", r"oman\s*sports?|عمان\s*الرياضية", r"\b(2)\b"),
    ("auto_free_arryadia", "الرياضية المغربية", "sports", r"arryadia|الرياضية\s*المغربية", r"\b(tnt|2)\b"),
    ("auto_free_aljazeera", "الجزيرة", "news", r"^al\s*jazeera(\s*arabic)?(\s*hd)?$|الجزيرة$", r"(english|balkan|doc|mubasher|360)"),
    ("auto_free_alarabiya", "العربية", "news", r"^al\s*arabiya(\s*hd)?$|العربية$", r"(business|hadath|fm)"),
    ("auto_free_alhadath", "الحدث", "news", r"al\s*hadath|الحدث", r"(business)"),
    ("auto_free_skynewsar", "سكاي نيوز عربية", "news", r"sky\s*news\s*arabia|سكاي\s*نيوز", r"(radio)"),
    ("auto_free_roya", "رؤيا", "news", r"^roya(\s*tv|\s*news)?$|رؤيا", r"(kids|drama|comedy|music)"),
]

def hunt_official_free():
    from concurrent.futures import ThreadPoolExecutor
    url = "https://iptv-org.github.io/iptv/languages/ara.m3u"
    try:
        raw = fetch(url, timeout=10)
    except Exception as e:
        print(f"[FREE] fetch error: {e}")
        return []

    lines = [l.strip() for l in raw.splitlines() if l.strip()]
    candidates = {}
    for i, line in enumerate(lines):
        if not line.startswith("#EXTINF"):
            continue
        name = line.rsplit(",", 1)[-1].strip()
        logo_m = re.search(r'tvg-logo="([^"]+)"', line)
        logo = logo_m.group(1) if logo_m else ""
        stream_url = ""
        for j in range(i + 1, min(i + 4, len(lines))):
            if lines[j].startswith("http"):
                stream_url = lines[j]
                break
        if not stream_url or BAD_URL_RE.search(stream_url):
            continue
        for cid, title, cat, pat, exc in OFFICIAL_FREE_SPECS:
            if re.search(pat, name, re.I) and not re.search(exc, name, re.I):
                candidates.setdefault(cid, []).append((title, cat, logo, stream_url))

    def check_one(item):
        cid, entries = item
        for title, cat, logo, u in entries[:3]:
            try:
                t0 = time.time()
                body = fetch(u, timeout=4, max_bytes=512)
                if "#EXTM3U" in body:
                    ms = int((time.time() - t0) * 1000)
                    tag = "رسمي 24/7 - متعدد الجودات" if "#EXT-X-STREAM-INF" in body else "رسمي 24/7"
                    return {
                        "id": cid,
                        "category_id": cat,
                        "name": title,
                        "logo": logo,
                        "type": "hls",
                        "servers": [{"name": f"سيرفر 1 ({tag})", "url": u, "headers": {"User-Agent": VLC_UA}}],
                        "_ms": ms,
                    }
            except Exception:
                pass
        return None

    results = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for res in ex.map(check_one, candidates.items()):
            if res:
                ms = res.pop("_ms")
                print(f"[FREE 24/7 OK] {res['name']} ({ms}ms)")
                results.append(res)
    order_map = {spec[0]: idx for idx, spec in enumerate(OFFICIAL_FREE_SPECS)}
    results.sort(key=lambda x: order_map.get(x["id"], 999))
    return results

def preserve_previous_bein():
    pass

def _clean_servers(srvs):
    cleaned = []
    for s in srvs or []:
        u = str(s.get("url", ""))
        if any(h in u for h in DROP_HOSTS) or BAD_URL_RE.search(u):
            continue
        cleaned.append(s)
    return cleaned

def main():
    bucket = {}
    hunt_albaplayer(bucket)
    hunt_telegram(bucket)
    free_channels = hunt_official_free()

    with open(SOURCE_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    prev_bein_map = {}
    prev_free_list = []
    existing = []
    for c in data.get("channels", []):
        cid = str(c.get("id", ""))
        if cid.startswith("auto_bein_"):
            prev_bein_map[cid] = c
        elif cid.startswith("auto_free_"):
            prev_free_list.append(c)
        else:
            existing.append(c)

    bein_channels = []
    seen_bein = set()
    for item in sorted(bucket.values(), key=lambda x: x["order"]):
        item["raw"].sort(key=lambda x: x[0])
        servers = []
        for idx, (_, q, tag, url, hdrs) in enumerate(item["raw"][:8], start=1):
            parts = [p for p in (tag, q) if p]
            label = f"سيرفر {idx} ({' | '.join(parts)})" if parts else f"سيرفر {idx}"
            servers.append({"name": label, "url": url, "headers": hdrs})
        servers = _clean_servers(servers)
        cid = item["id"]
        if not servers and cid in prev_bein_map:
            servers = _clean_servers(prev_bein_map[cid].get("servers"))
        if not servers:
            continue
        seen_bein.add(cid)
        bein_channels.append({
            "id": cid,
            "category_id": "sports",
            "name": item["name"],
            "logo": BEIN_LOGOS.get(cid, BEIN_FALLBACK_LOGO),
            "type": "hls",
            "servers": servers,
        })

    # الحفاظ على أي قناة beIN عربية سابقة لم تُلتقط في هذه الجولة (بدون السيرفرات الإنجليزية)
    for n in range(1, 10):
        cid = f"auto_bein_{n}"
        if cid not in seen_bein and cid in prev_bein_map:
            old_srvs = _clean_servers(prev_bein_map[cid].get("servers"))
            if old_srvs:
                old_ch = dict(prev_bein_map[cid])
                old_ch["logo"] = BEIN_LOGOS.get(cid, BEIN_FALLBACK_LOGO)
                old_ch["servers"] = old_srvs
                bein_channels.append(old_ch)

    bein_channels.sort(key=lambda c: int(c["id"].split("_")[-1]) if c["id"].split("_")[-1].isdigit() else 99)

    if not free_channels and prev_free_list:
        free_channels = prev_free_list

    data["channels"] = bein_channels + free_channels + existing
    if isinstance(data.get("version"), int):
        data["version"] += 1

    with open(SOURCE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"\n[✓] Saved {len(bein_channels)} Arabic beIN channels + {len(free_channels)} Official 24/7 channels!")

if __name__ == "__main__":
    main()
