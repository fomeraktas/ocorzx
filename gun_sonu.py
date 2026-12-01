import html, json, os, urllib.request, urllib.parse, urllib.error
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

# ---- Kaspi ----
KASPI = os.environ.get("KASPI_TOKEN")
if KASPI:
    def kp(url):
        req = urllib.request.Request(url, headers={"X-Auth-Token": KASPI,
            "Content-Type": "application/vnd.api+json", "Accept": "application/vnd.api+json",
            "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    try:
        base = "https://kaspi.kz/shop/api/v2/"
        ms1 = int(start.timestamp() * 1000)
        ms2 = int(now.timestamp() * 1000)
        orders, errs = {}, []
        for stt in ["NEW", "SIGN_REQUIRED", "PICKUP", "DELIVERY", "KASPI_DELIVERY", "ARCHIVE"]:
            page = 0
            try:
                while True:
                    d = kp(base + f"orders?page[number]={page}&page[size]=100&filter[orders][state]={stt}"
                           f"&filter[orders][creationDate][$ge]={ms1}&filter[orders][creationDate][$le]={ms2}")
                    for o in d.get("data") or []:
                        orders[o["id"]] = o.get("attributes") or {}
                    if page + 1 >= int((d.get("meta") or {}).get("pageCount") or 1): break
                    page += 1
            except urllib.error.HTTPError as e:
                errs.append(f"{stt}: {e}")
            except Exception as e:
                errs.append(f"{stt}: bağlantı yok ({e})")
                break
        bad = {"CANCELLED", "CANCELLING", "RETURNED", "KASPI_DELIVERY_RETURN_REQUESTED"}
        kprods, ksum, kcnt = {}, 0, 0
        for oid, a in orders.items():
            if a.get("status") in bad: continue
            kcnt += 1
            ksum += a.get("totalPrice") or 0
            for e in kp(base + f"orders/{oid}/entries").get("data") or []:
                ea = e.get("attributes") or {}
                off = ea.get("offer") or {}
                n =
