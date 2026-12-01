import html, json, os, urllib.request, urllib.parse
from datetime import datetime, timedelta, timezone

SB_URL = "https://mcepwpnslnopprsxsqqk.supabase.co"
SB_KEY = os.environ["SB_KEY"]
TG_TOKEN = os.environ["TELEGRAM_TOKEN"]
TG_CHAT = os.environ["TELEGRAM_CHAT_ID"]
TZ = timezone(timedelta(hours=5))  # Almaty

def sb(path):
    req = urllib.request.Request(SB_URL + "/rest/v1/" + path,
        headers={"apikey": SB_KEY, "Authorization": "Bearer " + SB_KEY})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

now = datetime.now(TZ)
start = now.replace(hour=0, minute=0, second=0, microsecond=0)
start_utc = start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

hist = sb("history?select=order_num,total_items,secs,user_name,ts,item_details"
          f"&ts=gte.{start_utc}&order=ts.asc&limit=10000")
ordr = sb("orders?select=data,updated_at&order=updated_at.desc&limit=1")
cur = (ordr[0].get("data") if ordr else None) or []

prods = {}
items = 0
for h in hist:
    items += h.get("total_items") or 0
    for it in h.get("item_details") or []:
        n = it.get("name", "?")
        prods[n] = prods.get(n, 0) + (it.get("qty") or 1)
pending = [o for o in cur if not all(i.get("scanned") for i in o.get("items", []))]

lines = [f"📦 <b>Gün sonu — {now.strftime('%d.%m.%Y')}</b>", "",
         f"Toplam sipariş: <b>{len(hist) + len(pending)}</b>",
         f"Hazırlanan: <b>{len(hist)}</b>",
         f"Toplam ürün: <b>{items}</b> adet", ""]
for n, q in sorted(prods.items(), key=lambda x: -x[1]):
    lines.append(f"• {html.escape(n)} — {q}")

# ---- Flip.kz ----
FLIP = os.environ.get("FLIP_TOKEN")
if FLIP:
    def fl(path):
        req = urllib.request.Request("https://partner.flip.kz/api/v1/" + path,
            headers={"Authorization": FLIP, "Accept": "application/json", "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    try:
        day = now.strftime("%Y-%m-%d")
        fprods, fcnt, page = {}, 0, 1
        while True:
            st = fl(f"statistics/sales?dateFrom={day}&dateTo={day}&include=items&limit=500&page={page}")
            for r in (st.get("items") or {}).get("rows") or []:
                if r.get("type") == "sale":
                    c = r.get("cnt") or 1
                    fcnt += c
                    fprods[r.get("name", "?")] = fprods.get(r.get("name", "?"), 0) + c
            pg = (st.get("items") or {}).get("pagination") or {}
            if page >= int(pg.get("pages") or 1): break
            page += 1
        od = fl("orders?page=1&limit=100")
        fpend = int(od["meta"][0]["pagination"][0]["total"]) if od.get("meta") else 0
        lines += ["", "🟣 <b>Flip</b>",
                  f"Satılan: <b>{fcnt}</b> adet",
                  f"Bekleyen sipariş: <b>{fpend}</b>"]
        for n, q in sorted(fprods.items(), key=lambda x: -x[1]):
            lines.append(f"• {html.escape(n)} — {q}")
    except Exception as e:
        lines += ["", f"🟣 Flip: veri alınamadı ({html.escape(str(e))[:100]})"]

text = "\n".join(lines)
chunks, buf = [], ""
for ln in lines:
    if len(buf) + len(ln) + 1 > 3900:
        chunks.append(buf); buf = ""
    buf += ln + "\n"
chunks.append(buf)
for c in chunks:
    data = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": c, "parse_mode": "HTML"}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=data, timeout=30)
print(text)
