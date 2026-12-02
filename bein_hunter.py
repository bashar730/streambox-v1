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

def hunt_telegram(bucket):
    creds, seen = [], set()
    for ch in TG_CHANNELS:
        try:
            page = html.unescape(fetch(f"https://t.me/s/{ch}", timeout=10))
            for u in re.findall(r"https?://[^\s\"<>]+get\.php[^\s\"<>]+", page):
                p = urllib.parse.urlparse(u.rstrip(".,;)]'\""))
                qs = urllib.parse.parse_qs(p.query)
                user, pw = qs.get("username", [""])[0], qs.get("password", [""])[0]
                host = f"{p.scheme}://{p.netloc}"
                if user and pw and (host, user, pw) not in seen:
                    seen.add((host, user, pw))
                    creds.append((host, user, pw))
        except Exception as e:
            print(f"[TG] @{ch} error: {e}")

    print(f"[TG] Extracted {len(creds)} accounts. Filtering active & multi-connection...")
    active_list = []
    for host, user, pw in creds[:45]:
        try:
            api = f"{host}/player_api.php?username={urllib.parse.quote(user)}&password={urllib.parse.quote(pw)}"
            info = json.loads(fetch(api, timeout=3.5)).get("user_info", {})
            if str(info.get("status", "")).lower() != "active":
                continue
            cons = int(info.get("active_cons") or 0)
            mx = int(info.get("max_connections") or 1)
            if cons >= mx:
                continue
            tier = 1 if mx >= 2 else 3
            active_list.append((tier, cons - mx, host, user, pw, cons, mx))
        except Exception:
            pass

    active_list.sort(key=lambda x: (x[0], x[1]))
    print(f"[TG] Active free accounts: {len(active_list)} (multi: {sum(1 for x in active_list if x[0] == 1)})")

    live_hosts = 0
    for tier, _, host, user, pw, cons, mx in active_list:
        if live_hosts >= 3:
            break
        try:
            api = f"{host}/player_api.php?username={urllib.parse.quote(user)}&password={urllib.parse.quote(pw)}"
            streams = json.loads(fetch(api + "&action=get_live_streams", timeout=10))
            if not isinstance(streams, list):
                continue

            matched = []
            for s in streams:
                res = normalize_bein(str(s.get("name", "")), require_ar=True)
                if res and s.get("stream_id"):
                    matched.append((res, s.get("stream_id"), str(s.get("stream_icon") or "")))
            if not matched:
                continue

            matched.sort(key=lambda x: Q_RANK.get(x[0][2], 3))
            sample_id = matched[0][1]
            test_url = f"{host}/live/{urllib.parse.quote(user)}/{urllib.parse.quote(pw)}/{sample_id}.m3u8"
            t0 = time.time()
            body = fetch(test_url, timeout=5, max_bytes=300)
            ms = int((time.time() - t0) * 1000)
            if "#EXTM3U" not in body:
                continue

            live_hosts += 1
            tag = f"متعدد {cons}/{mx}" if mx >= 2 else "فردي"
            print(f"[TG OK] {host} ({cons}/{mx}, {ms}ms) -> {len(matched)} Arabic beIN streams")
            for (key, title, q, order), sid, logo in matched:
                m3u8 = f"{host}/live/{urllib.parse.quote(user)}/{urllib.parse.quote(pw)}/{sid}.m3u8"
                add_server(bucket, key, title, order, m3u8, tier, q, tag, ms, logo)
        except Exception:
            pass

def hunt_github(bucket):
    for m3u_url in GITHUB_M3US:
        try:
            lines = fetch(m3u_url, timeout=10).splitlines()
            for i, l in enumerate(lines):
                if not l.startswith("#EXTINF"):
                    continue
                name = l.split(",")[-1].strip()
                res = normalize_bein(name, require_ar=False)
                if not res:
                    continue
                logo_m = re.search(r'tvg-logo="([^"]+)"', l)
                logo = logo_m.group(1) if logo_m else ""
                for j in range(i + 1, min(i + 4, len(lines))):
                    if lines[j].startswith("http"):
                        link = lines[j].strip()
                        if BAD_URL_RE.search(link):
                            break
                        try:
                            t0 = time.time()
                            body = fetch(link, timeout=5, max_bytes=250)
                            ms = int((time.time() - t0) * 1000)
                            if "#EXTM3U" in body:
                                key, title, q, order = res
                                add_server(bucket, key, title, order, link, 2, q, "مباشر", ms, logo)
                                print(f"[GH OK] {title} ({ms}ms) -> {link[:50]}")
                        except Exception:
                            pass
                        break
        except Exception as e:
            print(f"[GH] error: {e}")

def preserve_previous_bein():
    try:
        with open(SOURCE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if any(str(c.get("id", "")).startswith("auto_bein_") for c in data.get("channels", [])):
            return
        prev_raw = subprocess.check_output(
            ["git", "show", "HEAD:source.json"], cwd=BASE_DIR, stderr=subprocess.DEVNULL
        ).decode("utf-8", "ignore")
        prev_bein = [c for c in json.loads(prev_raw).get("channels", []) if str(c.get("id", "")).startswith("auto_bein_")]
        if prev_bein:
            data["channels"] = prev_bein + data.get("channels", [])
            with open(SOURCE_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            print(f"[✓] Preserved {len(prev_bein)} previous beIN channels from HEAD.")
    except Exception as e:
        print(f"[!] Preserve skipped: {e}")

def main():
    bucket = {}
    hunt_albaplayer(bucket)
    hunt_telegram(bucket)
    hunt_github(bucket)

    if not bucket:
        print("[!] No live HLS beIN servers found this run; preserving existing channels.")
        preserve_previous_bein()
        return

    with open(SOURCE_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    existing = [c for c in data.get("channels", []) if not str(c.get("id", "")).startswith("auto_bein_")]
    bein_channels = []
    for item in sorted(bucket.values(), key=lambda x: x["order"]):
        item["raw"].sort(key=lambda x: x[0])
        servers = []
        for idx, (_, q, tag, url, hdrs) in enumerate(item["raw"][:8], start=1):
            parts = [p for p in (tag, q) if p]
            label = f"سيرفر {idx} ({' | '.join(parts)})" if parts else f"سيرفر {idx}"
            servers.append({"name": label, "url": url, "headers": hdrs})
        bein_channels.append({
            "id": item["id"],
            "category_id": "sports",
            "name": item["name"],
            "logo": item["logo"],
            "type": "hls",
            "servers": servers,
        })

    data["channels"] = bein_channels + existing
    if isinstance(data.get("version"), int):
        data["version"] += 1

    with open(SOURCE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"\n[✓] Saved {len(bein_channels)} live beIN Sports HLS channels (AlbaPlayer + TG + GH)!")

if __name__ == "__main__":
    main()
