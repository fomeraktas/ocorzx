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
                n = off.get("name") or ea.get("name") or off.get("code") or "?"
                kprods[n] = kprods.get(n, 0) + int(ea.get("quantity") or 1)
        lines += ["", "🔴 <b>Kaspi</b>",
                  f"Bugün gelen sipariş: <b>{kcnt}</b>",
                  f"Ürün: <b>{sum(kprods.values())}</b> adet | Tutar: <b>{int(ksum):,}</b> ₸".replace(",", " ")]
        for n, q in sorted(kprods.items(), key=lambda x: -x[1]):
            lines.append(f"• {html.escape(n)} — {q}")
        if errs and not orders:
            lines.append("⚠️ " + html.escape(errs[0])[:150])
        print("Kaspi errors:", errs)
    except Exception as e:
        lines += ["", f"🔴 Kaspi: veri alınamadı ({html.escape(str(e))[:100]})"]

# ---- Flip.kz ----
FLIP = os.environ.get("FLIP_TOKEN")
if FLIP:
    def fl(path):
        req = urllib.request.Request("https://partner.flip.kz/api/v1/" + path,
            headers={"Authorization": FLIP, "Accept": "application/json", "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    def sales(d1, d2):
        rows, page = [], 1
        while True:
            st = fl(f"statistics/sales?dateFrom={d1}&dateTo={d2}&include=items&limit=500&page={page}")
            it = st.get("items") or {}
            rows += it.get("rows") or []
            if page >= int((it.get("pagination") or {}).get("pages") or 1): break
            page += 1
        return rows
    try:
        day = now.strftime("%Y-%m-%d")
        # kod -> urun adi (son 1 yilin Flip satislarindan)
        names = {}
        for r in sales((now - timedelta(days=365)).strftime("%Y-%m-%d"), day):
            for c in str(r.get("supplierCodes") or "").replace(";", ",").split(","):
                if c.strip(): names[c.strip()] = r.get("name")
        # bugun satilanlar
        fsold = {}
        for r in sales(day, day):
            if r.get("type") == "sale":
                fsold[r.get("name", "?")] = fsold.get(r.get("name", "?"), 0) + (r.get("cnt") or 1)
        # bekleyen siparisler
        fpend, page = {}, 1
        while True:
            od = fl(f"orders?page={page}&limit=100")
            for g in od.get("data") or []:
                for it in g.get("items") or []:
                    codes = it.get("partnerCodes") or []
                    n = next((names[c] for c in codes if c in names), None) or (", ".join(codes) or str(it.get("produceId")))
                    fpend[n] = fpend.get(n, 0) + 1
            pg = od["meta"][0]["pagination"][0] if od.get("meta") else {}
            if page >= int(pg.get("pages") or 1): break
            page += 1
        lines += ["", "🟣 <b>Flip</b>", f"Bekleyen: <b>{sum(fpend.values())}</b> adet"]
        for n, q in sorted(fpend.items(), key=lambda x: -x[1]):
            lines.append(f"• {html.escape(n)} — {q}")
        lines.append(f"Bugün teslim edilen: <b>{sum(fsold.values())}</b> adet")
        for n, q in sorted(fsold.items(), key=lambda x: -x[1]):
            lines.append(f"• {html.escape(n)} — {q}")
    except Exception as e:
        lines += ["", f"🟣 Flip: veri alınamadı ({html.escape(str(e))[:100]})"]

# ---- Wildberries ----
WB = os.environ.get("WB_TOKEN")
if WB:
    try:
        req = urllib.request.Request(
            f"https://statistics-api.wildberries.ru/api/v1/supplier/orders?dateFrom={now.strftime('%Y-%m-%d')}&flag=1",
            headers={"Authorization": WB, "Accept": "application/json", "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            rows = json.load(r) or []
        wprods, wsum, wcnt, wcanc = {}, 0.0, 0, 0
        for o in rows:
            if o.get("isCancel"):
                wcanc += 1
                continue
            wcnt += 1
            wsum += float(o.get("priceWithDisc") or o.get("finishedPrice") or 0)
            n = " ".join(x for x in [o.get("subject"), o.get("brand"), o.get("supplierArticle")] if x) or str(o.get("nmId"))
            wprods[n] = wprods.get(n, 0) + 1
        print("WB sample:", json.dumps(rows[:1], ensure_ascii=False)[:600])
        lines += ["", "🟪 <b>Wildberries</b>",
                  f"Bugün gelen sipariş: <b>{wcnt}</b>" + (f" (iptal: {wcanc})" if wcanc else ""),
                  f"Tutar: <b>{int(wsum):,}</b>".replace(",", " ")]
        for n, q in sorted(wprods.items(), key=lambda x: -x[1]):
            lines.append(f"• {html.escape(n)} — {q}")
    except Exception as e:
        lines += ["", f"🟪 Wildberries: veri alınamadı ({html.escape(str(e))[:100]})"]

# ---- Shopify ----
SHOP = os.environ.get("SHOPIFY_TOKEN")
if SHOP:
    try:
        q = """query($c:String,$q:String){orders(first:100,after:$c,query:$q){
          pageInfo{hasNextPage endCursor}
          nodes{cancelledAt currentTotalPriceSet{shopMoney{amount}}
            lineItems(first:50){nodes{name quantity}}}}}"""
        qs = "created_at:>=" + start.isoformat()
        sprods, ssum, scnt, cursor = {}, 0.0, 0, None
        while True:
            body = json.dumps({"query": q, "variables": {"c": cursor, "q": qs}}).encode()
            req = urllib.request.Request("https://orzax-kz.myshopify.com/admin/api/2025-01/graphql.json",
                data=body, headers={"X-Shopify-Access-Token": SHOP, "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                res = json.load(r)
            od = res["data"]["orders"]
            for o in od["nodes"]:
                if o.get("cancelledAt"): continue
                scnt += 1
                ssum += float(o["currentTotalPriceSet"]["shopMoney"]["amount"])
                for li in o["lineItems"]["nodes"]:
                    sprods[li["name"]] = sprods.get(li["name"], 0) + li["quantity"]
            if not od["pageInfo"]["hasNextPage"]: break
            cursor = od["pageInfo"]["endCursor"]
        lines += ["", "🟢 <b>Shopify (orzax.kz)</b>",
                  f"Bugün gelen sipariş: <b>{scnt}</b>",
                  f"Ürün: <b>{sum(sprods.values())}</b> adet | Tutar: <b>{int(ssum):,}</b> ₸".replace(",", " ")]
        for n, qn in sorted(sprods.items(), key=lambda x: -x[1]):
            lines.append(f"• {html.escape(n)} — {qn}")
    except Exception as e:
        lines += ["", f"🟢 Shopify: veri alınamadı ({html.escape(str(e))[:100]})"]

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
