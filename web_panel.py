import json
import os
import subprocess
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs

FILE_PATH = "source.json"
DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36"
}

def load_data():
    with open(FILE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)

def save_data(data):
    with open(FILE_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def push_github(data):
    data["version"] = data.get("version", 1) + 1
    save_data(data)
    try:
        subprocess.run(["git", "add", FILE_PATH], check=True)
        subprocess.run(["git", "commit", "-m", f"Update channels v{data['version']}"], check=True)
        subprocess.run(["git", "push", "origin", "main"], check=True)
        return f"✅ تم الإرسال بنجاح إلى streambox-v1 (الإصدار {data['version']})!"
    except Exception as e:
        return f"⚠️ تم الحفظ محلياً فقط. خطأ الرفع: {e}"

def render_page(message=""):
    data = load_data()
    cats_options = "".join(
        f'<option value="{c["id"]}">{c["name"]}</option>' for c in data.get("categories", [])
    )
    channels_html = ""
    for idx, ch in enumerate(data.get("channels", [])):
        servers_list = "".join(f"<li>{s['name']} — <small>{s['url'][:45]}...</small></li>" for s in ch.get("servers", []))
        channels_html += f"""
        <div class="card">
            <div class="ch-head">
                <strong>{idx+1}. {ch['name']}</strong>
                <form method="POST" action="/delete" style="margin:0;">
                    <input type="hidden" name="idx" value="{idx}">
                    <button type="submit" class="btn-del">حذف</button>
                </form>
            </div>
            <ul class="srv-list">{servers_list}</ul>
            <form method="POST" action="/add_server">
                <input type="hidden" name="idx" value="{idx}">
                <input type="text" name="server_name" placeholder="اسم سيرفر احتياطي (مثلاً سيرفر 2)" required>
                <input type="text" name="url" placeholder="رابط البث الجديد (.m3u8)" required>
                <button type="submit" class="btn-sub">+ إضافة سيرفر احتياطي</button>
            </form>
        </div>
        """

    msg_box = f'<div class="msg">{message}</div>' if message else ""

    return f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>لوحة تحكم StreamBox</title>
<style>
    body {{ font-family: sans-serif; background: #0f172a; color: #f8fafc; margin: 0; padding: 15px; }}
    h1, h2 {{ text-align: center; color: #38bdf8; }}
    .box, .card {{ background: #1e293b; padding: 15px; border-radius: 10px; margin-bottom: 15px; }}
    input, select, button {{ width: 100%; padding: 10px; margin: 6px 0; border-radius: 6px; border: none; box-sizing: border-box; font-size: 15px; }}
    input, select {{ background: #334155; color: #fff; }}
    button {{ cursor: pointer; font-weight: bold; }}
    .btn-add {{ background: #22c55e; color: #fff; }}
    .btn-push {{ background: #3b82f6; color: #fff; font-size: 17px; padding: 14px; }}
    .btn-clear {{ background: #f59e0b; color: #000; padding: 10px; }}
    .btn-del {{ background: #ef4444; color: #fff; width: auto; padding: 5px 12px; font-size: 13px; }}
    .btn-sub {{ background: #0ea5e9; color: #fff; padding: 8px; font-size: 13px; }}
    .ch-head {{ display: flex; justify-content: space-between; align-items: center; }}
    .srv-list {{ padding-right: 18px; color: #cbd5e1; font-size: 13px; }}
    .msg {{ background: #065f46; padding: 12px; border-radius: 8px; margin-bottom: 15px; text-align: center; font-weight: bold; }}
</style>
</head>
<body>
    <h1>📺 لوحة تحكم StreamBox</h1>
    {msg_box}

    <form method="POST" action="/push">
        <button type="submit" class="btn-push">🚀 إرسال التحديثات إلى GitHub (الإصدار: {data.get('version', 1)})</button>
    </form>

    <form method="POST" action="/clear_matches">
        <button type="submit" class="btn-clear">🧹 مسح مباريات اليوم القديمة فقط</button>
    </form>

    <div class="box">
        <h2>➕ إضافة قناة أو مباراة جديدة</h2>
        <form method="POST" action="/add">
            <input type="text" name="name" placeholder="الاسم (مثلاً: برشلونة × ريال مدريد | 10:00 م)" required>
            <input type="text" name="url" placeholder="رابط البث (https://...)" required>
            <input type="text" name="server_name" placeholder="اسم السيرفر (الافتراضي: سيرفر 1)">
            <select name="category_id">{cats_options}</select>
            <select name="type">
                <option value="hls">بث مباشر (HLS)</option>
                <option value="web">صفحة ويب (Web)</option>
            </select>
            <button type="submit" class="btn-add">حفظ</button>
        </form>
    </div>

    <h2>📋 القنوات والمباريات الحالية ({len(data.get('channels', []))})</h2>
    {channels_html}
</body>
</html>"""

class PanelHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(render_page().encode("utf-8"))

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        post_data = parse_qs(self.rfile.read(length).decode("utf-8"))
        data = load_data()
        msg = ""

        if self.path == "/add":
            name = post_data.get("name", [""])[0].strip()
            url = post_data.get("url", [""])[0].strip().replace("Https://", "https://").replace("Http://", "http://")
            srv_name = post_data.get("server_name", [""])[0].strip() or "سيرفر 1"
            cat_id = post_data.get("category_id", ["matches_today"])[0]
            ch_type = post_data.get("type", ["hls"])[0]
            if name and url:
                data["channels"].append({
                    "id": f"ch_{len(data['channels'])+1}_{abs(hash(name)) % 1000}",
                    "category_id": cat_id,
                    "name": name,
                    "logo": "",
                    "type": ch_type,
                    "servers": [{"name": srv_name, "url": url, "headers": DEFAULT_HEADERS}]
                })
                save_data(data)
                msg = f"✅ تمت إضافة '{name}' بنجاح!"

        elif self.path == "/add_server":
            idx = int(post_data.get("idx", [-1])[0])
            srv_name = post_data.get("server_name", ["سيرفر احتياطي"])[0].strip()
            url = post_data.get("url", [""])[0].strip().replace("Https://", "https://").replace("Http://", "http://")
            if 0 <= idx < len(data["channels"]) and url:
                data["channels"][idx]["servers"].append({
                    "name": srv_name, "url": url, "headers": DEFAULT_HEADERS
                })
                save_data(data)
                msg = f"✅ تم إضافة '{srv_name}' إلى '{data['channels'][idx]['name']}'."

        elif self.path == "/delete":
            idx = int(post_data.get("idx", [-1])[0])
            if 0 <= idx < len(data["channels"]):
                removed = data["channels"].pop(idx)
                save_data(data)
                msg = f"🗑️ تم حذف '{removed['name']}'."

        elif self.path == "/clear_matches":
            data["channels"] = [ch for ch in data["channels"] if ch.get("category_id") != "matches_today"]
            save_data(data)
            msg = "🧹 تم مسح جميع مباريات اليوم القديمة بنجاح!"

        elif self.path == "/push":
            msg = push_github(data)

        self.send_response(200)
        self.send_header("Content-type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(render_page(msg).encode("utf-8"))

if __name__ == "__main__":
    print("🚀 لوحة التحكم تعمل الآن على: http://127.0.0.1:5000")
    HTTPServer(("0.0.0.0", 5000), PanelHandler).serve_forever()
