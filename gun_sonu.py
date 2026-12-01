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

def fmt_t(s):
    s = int(s or 0); return f"{s//60} dk {s%60} sn" if s >= 60 else f"{s} sn"
def hhmm(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(TZ).strftime("%H:%M")

lines = [f"📦 <b>Depo gün sonu — {now.strftime('%d.%m.%Y')}</b>", ""]
if not hist:
    lines.append("Bugün toplanan sipariş yok.")
else:
    items = sum(h.get("total_items") or 0 for h in hist)
    lines.append(f"✅ Toplanan sipariş: <b>{len(hist)}</b> | Ürün: <b>{items}</b> adet")
    lines.append(f"🕐 {hhmm(hist[0]['ts'])} – {hhmm(hist[-1]['ts'])}")
    users, prods = {}, {}
    for h in hist:
        u = users.setdefault(h.get("user_name") or "—", [0, 0, 0])
        u[0] += 1; u[1] += h.get("total_items") or 0; u[2] += h.get("secs") or 0
        for it in h.get("item_details") or []:
            prods[it.get("name", "?")] = prods.get(it.get("name", "?"), 0) + (it.get("qty") or 1)
    lines += ["", "👤 <b>Çalışanlar</b>"]
    for n, (o, i, s) in sorted(users.items(), key=lambda x: -x[1][0]):
        lines.append(f"• {html.escape(n)}: {o} sipariş / {i} adet / ort. {fmt_t(s / o)}")
    lines += ["", "🔝 <b>En çok giden</b>"]
    for n, q in sorted(prods.items(), key=lambda x: -x[1])[:10]:
        lines.append(f"• {html.escape(n)} — {q}")

pending = [o for o in cur if not all(i.get("scanned") for i in o.get("items", []))]
lines += ["", "⏳ <b>Bekleyen</b>"]
if not pending:
    lines.append("Hepsi tamamlandı ✅")
else:
    lines.append(f"{len(pending)} sipariş:")
    for o in pending[:30]:
        names = ", ".join(sorted({i.get("name", "?") for i in o.get("items", [])}))
        done = sum(1 for i in o["items"] if i.get("scanned"))
        lines.append(f"• №{o.get('num')} ({done}/{len(o['items'])}) — {html.escape(names)}")
    if len(pending) > 30:
        lines.append(f"… +{len(pending) - 30}")

text = "\n".join(lines)
data = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": text, "parse_mode": "HTML"}).encode()
urllib.request.urlopen(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=data, timeout=30)
print(text)
