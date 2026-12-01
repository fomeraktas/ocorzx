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
