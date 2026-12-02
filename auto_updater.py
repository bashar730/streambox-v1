#!/usr/bin/env python3
import json
import os
import re
import ssl
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

SOURCE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "source.json")
EXTRA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "extra_links.txt")

UA = "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36"
YEMEN_TZ = timezone(timedelta(hours=3))
SSL_CTX = ssl.create_default_context()

# قوائم M3U مفتوحة ومحدثة يومياً على GitHub
M3U_SOURCES = [
    "https://iptv-org.github.io/iptv/categories/sports.m3u",
    "https://iptv-org.github.io/iptv/languages/ara.m3u",
]

# كلمات مفتاحية لاختيار القنوات الرياضية العربية والمهمة فقط
SPORTS_KEYWORDS = [
    "alkass", "al kass", "الكأس", "الكاس",
    "bein", "بين سبورت",
    "ad sports", "abu dhabi sport", "أبوظبي الرياضية", "ابوظبي الرياضية",
    "dubai sport", "دبي الرياضية",
    "ssc", "ksa sport", "السعودية الرياضية",
    "arryadia", "الرياضية المغربية",
    "on time", "ontime", "أون تايم", "اون تايم",
    "kuwait sport", "الكويت الرياضية",
    "oman sport", "عمان الرياضية",
    "sharjah sport", "الشارقة الرياضية",
    "bahrain sport", "البحرين الرياضية",
    "iraqia sport", "العراقية الرياضية",
    "yas", "ياس"
]


def http_get(url, timeout=8, max_bytes=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        lm = resp.headers.get("Last-Modified") or ""
        data = resp.read(max_bytes) if max_bytes else resp.read()
        return resp.status, ctype, lm, data.decode("utf-8", errors="ignore")


def format_time_ar(dt):
    h = dt.hour
    m = dt.minute
    period = "ص" if h < 12 else "م"
    h12 = h % 12 or 12
    return f"{h12:02d}:{m:02d} {period}"


def fetch_matches_yallakora(now_yemen):
    matches = []
    date_str = f"{now_yemen.month}/{now_yemen.day}/{now_yemen.year}"
    url = f"https://www.yallakora.com/match-center?date={date_str}"
    try:
        status, _, _, html = http_get(url, timeout=10)
        if status != 200:
            return []
        blocks = html.split('class="allData"')
        for blk in blocks[1:]:
            t1 = re.search(r'class="teams teamA".*?<p>(.*?)</p>', blk, re.S)
            t2 = re.search(r'class="teams teamB".*?<p>(.*?)</p>', blk, re.S)
            tm = re.search(r'class="time">\s*([0-9]{1,2}:[0-9]{2})', blk, re.S)
            ch = re.search(r'class="channel[^"]*">\s*(.*?)\s*<', blk, re.S)
            if t1 and t2:
                team_a = re.sub(r"\s+", " ", t1.group(1)).strip()
                team_b = re.sub(r"\s+", " ", t2.group(1)).strip()
                time_txt = ""
                if tm:
                    hh, mm = map(int, tm.group(1).split(":"))
                    # توقيت مصر (UTC+2 شتاءً) -> تحويل لتوقيت اليمن (+1 ساعة)
                    dt_m = now_yemen.replace(hour=hh, minute=mm, second=0) + timedelta(hours=1)
                    time_txt = format_time_ar(dt_m)
                channel_name = re.sub(r"\s+", " ", ch.group(1)).strip() if ch else ""
                matches.append({
                    "title": f"{team_a} × {team_b}" + (f" | {time_txt}" if time_txt else ""),
                    "channel": channel_name
                })
    except Exception as e:
        print(f"[!] تعذر جلب جدول يلا كورة: {e}")
    return matches


def fetch_matches_espn(now_yemen):
    matches = []
    date_str = now_yemen.strftime("%Y%m%d")
    url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/all/scoreboard?dates={date_str}"
    try:
        status, _, _, body = http_get(url, timeout=10)
        if status != 200:
            return []
        data = json.loads(body)
        for ev in data.get("events", [])[:15]:
            comps = ev.get("competitions", [{}])[0].get("competitors", [])
            if len(comps) >= 2:
                t1 = comps[0].get("team", {}).get("shortDisplayName", "")
                t2 = comps[1].get("team", {}).get("shortDisplayName", "")
                dt_iso = ev.get("date", "")
                time_txt = ""
                if dt_iso:
                    dt_utc = datetime.fromisoformat(dt_iso.replace("Z", "+00:00"))
                    time_txt = format_time_ar(dt_utc.astimezone(YEMEN_TZ))
                matches.append({
                    "title": f"{t1} × {t2}" + (f" | {time_txt}" if time_txt else ""),
                    "channel": "beIN Sports"
                })
    except Exception as e:
        print(f"[!] تعذر جلب جدول ESPN البديل: {e}")
    return matches


def parse_m3u(text):
    items = []
    current_name = None
    current_logo = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF"):
            logo_m = re.search(r'tvg-logo="([^"]*)"', line)
            current_logo = logo_m.group(1) if logo_m else ""
            parts = line.split(",", 1)
            current_name = parts[1].strip() if len(parts) > 1 else "قناة رياضية"
        elif line.startswith("http") and current_name:
            low = current_name.lower()
            if any(k in low for k in SPORTS_KEYWORDS):
                items.append({
                    "name": current_name,
                    "logo": current_logo,
                    "url": line,
                    "tag": "m3u"
                })
            current_name = None
            current_logo = ""
    return items


def collect_candidates():
    candidates = []
    seen_urls = set()

    # 1) روابطك اليدوية الإضافية من ملف extra_links.txt (إن وُجد)
    if os.path.exists(EXTRA_FILE):
        with open(EXTRA_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "|" not in line:
                    continue
                parts = [x.strip() for x in line.split("|")]
                name, url = parts[0], parts[1]
                stype = parts[2].lower() if len(parts) > 2 and parts[2].lower() in ("hls", "web") else "hls"
                if url not in seen_urls:
                    seen_urls.add(url)
                    candidates.append({"name": name, "logo": "", "url": url, "tag": "extra", "stype": stype})

    # 2) فحص قنوات سيرفر akhbarnewscdn المفتوحة (live1 إلى live10)
    for i in range(1, 11):
        u = f"https://ylp.akhbarnewscdn.store/cdn/live{i}/master.m3u8"
        if u not in seen_urls:
            seen_urls.add(u)
            candidates.append({"name": f"بث مباشر {i} (720p50)", "logo": "", "url": u, "tag": "live_mirror"})

    # 3) سحب قوائم M3U المفتوحة
    for src in M3U_SOURCES:
        try:
            st, _, _, text = http_get(src, timeout=12)
            if st == 200:
                for item in parse_m3u(text):
                    if item["url"] not in seen_urls:
                        seen_urls.add(item["url"])
                        candidates.append(item)
        except Exception as e:
            print(f"[!] تعذر قراءة القائمة {src}: {e}")

    return candidates


def validate_stream(item, today_utc_str):
    url = item["url"]
    if item.get("stype") == "web":
        return item
    try:
        st, ctype, lm, body = http_get(url, timeout=6, max_bytes=4096)
        if st != 200:
            return None
        if "text/html" in ctype or "#EXTM3U" not in body:
            return None
        if "#EXT-X-ENDLIST" in body:
            return None
        # لسيرفر akhbarnewscdn: نقبل فقط القناة المحدثة اليوم
        if item["tag"] == "live_mirror" and today_utc_str not in lm:
            return None
        return item
    except Exception:
        return None


def match_servers_for_channel(ch_hint, working_streams):
    hint = (ch_hint or "").lower()
    matched = []
    # أولوية للروابط الإضافية والمباشرة المحدثة اليوم
    live_mirrors = [s for s in working_streams if s["tag"] in ("extra", "live_mirror")]

    if any(k in hint for k in ["كأس", "كاس", "alkass"]):
        matched = [s for s in working_streams if any(w in s["name"].lower() for w in ["kass", "كأس", "كاس"])]
    elif any(k in hint for k in ["أبوظبي", "ابوظبي", "ad sport", "abu dhabi"]):
        matched = [s for s in working_streams if any(w in s["name"].lower() for w in ["abu dhabi", "ad sport", "أبوظبي"])]
    elif any(k in hint for k in ["دبي", "dubai"]):
        matched = [s for s in working_streams if any(w in s["name"].lower() for w in ["dubai", "دبي"])]
    elif any(k in hint for k in ["ssc", "السعودية"]):
        matched = [s for s in working_streams if any(w in s["name"].lower() for w in ["ssc", "ksa", "السعودية"])]
    elif any(k in hint for k in ["أون تايم", "اون تايم", "on time"]):
        matched = [s for s in working_streams if any(w in s["name"].lower() for w in ["on time", "ontime", "تايم"])]
    elif any(k in hint for k in ["bein", "بين", "بي ان", "بى ان"]):
        matched = [s for s in working_streams if "bein" in s["name"].lower()] + live_mirrors

    if not matched:
        matched = live_mirrors[:3] if live_mirrors else working_streams[:2]

    servers = []
    for idx, s in enumerate(matched[:4], start=1):
        servers.append({
            "name": f"سيرفر {idx} ({s['name'][:22]})",
            "url": s["url"],
            "type": s.get("stype", "hls"),
            "headers": {"User-Agent": UA}
        })
    return servers


def main():
    now_yemen = datetime.now(YEMEN_TZ)
    today_utc_str = datetime.now(timezone.utc).strftime("%d %b %Y")
    print(f"[*] بدء التحديث التلقائي - وقت اليمن: {now_yemen.strftime('%Y-%m-%d %H:%M')}")

    # 1. جلب وفحص الروابط بالتوازي
    candidates = collect_candidates()
    print(f"[*] جاري فحص {len(candidates)} رابط مرشح...")
    working = []
    with ThreadPoolExecutor(max_workers=15) as pool:
        futures = [pool.submit(validate_stream, c, today_utc_str) for c in candidates]
        for fut in as_completed(futures):
            res = fut.result()
            if res:
                working.append(res)

    print(f"[+] تم إيجاد {len(working)} رابط شغّال ومفتوح (HTTP 200 + #EXTM3U)")
    if not working:
        print("[!] لم يتم العثور على روابط شغالة حالياً، تم إلغاء التحديث للحفاظ على الملف القديم.")
        return

    # 2. جلب جدول مباريات اليوم
    matches = fetch_matches_yallakora(now_yemen)
    if not matches:
        print("[*] الانتقال للمصدر الاحتياطي لجلب المباريات (ESPN)...")
        matches = fetch_matches_espn(now_yemen)
    print(f"[+] تم جلب {len(matches)} مباراة لليوم.")

    # 3. قراءة source.json الحالي للحفاظ على الإعدادات والإعلانات
    with open(SOURCE_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    new_channels = [ch for ch in data.get("channels", []) if not str(ch.get("id","")).startswith(("match_", "sport_"))]

    # خريطة القنوات الجاهزة (مثل beIN Sports 1..9) لربطها بالمباريات تلقائياً
    ch_map = {}
    for ch in new_channels:
        m_num = re.search(r"bein\s*sports?\s*(\d+)", ch.get("name", ""), re.I)
        if m_num and ch.get("servers"):
            ch_map[f"bein_{m_num.group(1)}"] = ch["servers"]

    # قسم مباريات اليوم
    for i, m in enumerate(matches[:40], start=1):
        ch_hint = m.get("channel") or ""
        m_bein = re.search(r"(?:bein|بين|بي\s*ان)\s*(?:sports?|سبورتس?)?\s*(\d+)", ch_hint, re.I)
        if m_bein and f"bein_{m_bein.group(1)}" in ch_map:
            servers = ch_map[f"bein_{m_bein.group(1)}"]
        else:
            servers = match_servers_for_channel(ch_hint, working)
        if not servers:
            continue
        ch_suffix = f" [{m['channel']}]" if m["channel"] else ""
        new_channels.append({
            "id": f"match_{now_yemen.strftime('%Y%m%d')}_{i}",
            "category_id": "matches_today",
            "name": f"{m['title']}{ch_suffix}",
            "logo": "",
            "type": "hls",
            "servers": servers
        })

    # قسم القنوات الرياضية (شغّالة 24 ساعة)
    seen_names = set()
    sport_idx = 0
    for s in working:
        clean_name = s["name"].strip()
        if clean_name.lower() in seen_names:
            continue
        seen_names.add(clean_name.lower())
        sport_idx += 1
        new_channels.append({
            "id": f"sport_{sport_idx}",
            "category_id": "sports",
            "name": clean_name,
            "logo": s.get("logo", ""),
            "type": "hls",
            "servers": [{
                "name": "سيرفر مباشر (مفتوح)",
                "url": s["url"],
                "headers": {"User-Agent": UA}
            }]
        })
        if sport_idx >= 35:
            break

    # تحديث الملف فقط إذا تغيّرت القنوات فعلاً
    if data.get("channels") != new_channels:
        data["version"] = data.get("version", 15) + 1
        data["channels"] = new_channels
        with open(SOURCE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"[✓] تم تحديث source.json بنجاح (الإصدار: {data['version']} | إجمالي القنوات والمباريات: {len(new_channels)})")
    else:
        print("[=] لا يوجد تغيير جديد في القنوات.")


if __name__ == "__main__":
    main()
