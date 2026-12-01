import html, json, os, re, sys, time, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timedelta, timezone

TG_TOKEN = os.environ["TELEGRAM_TOKEN"]
TG_CHAT = str(os.environ["TELEGRAM_CHAT_ID"])
KASPI = os.environ.get("KASPI_TOKEN")
FLIP = os.environ.get("FLIP_TOKEN")
WB = os.environ.get("WB_TOKEN")
SH_ID, SH_SEC = os.environ.get("SHOPIFY_CLIENT_ID"), os.environ.get("SHOPIFY_CLIENT_SECRET")
TZ = timezone(timedelta(hours=5))  # Almaty
UA = "Mozilla/5.0"


class HTTPErr(Exception):
    pass


def get(url, headers, timeout=60, data=None, retry429=False):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")
        if "<" in body[:50]:
            body = re.sub(r"(?s)<(script|style|head).*?</\1>", " ", body)
            body = re.sub(r"<[^>]+>", " ", body)
        body = re.sub(r"\s+", " ", body).strip()[:300]
        if e.code == 429 and retry429:
            try:
                wait = int(float(e.headers.get("X-RateLimit-Retry") or e.headers.get("Retry-After") or 65))
            except Exception:
                wait = 65
            print("429, bekleniyor:", wait, "sn")
            time.sleep(min(max(wait, 5), 180) + 2)
            return get(url, headers, timeout, data, retry429 - 1 if retry429 is not True else 2)
        raise HTTPErr(f"HTTP {e.code}: {body}")


def money(x):
    return f"{int(round(x)):,}".replace(",", " ")


def block(title, cnt, qty, total, prods, cur="₸", extra=None):
    out = ["", f"{title}",
           f"Sipariş: <b>{cnt}</b> | Ürün: <b>{qty}</b> adet",
           f"Tutar: <b>{money(total)}</b> {cur}"]
    if extra:
        out += extra
    for n, (q, s) in sorted(prods.items(), key=lambda x: -x[1][0]):
        out.append(f"• {html.escape(str(n))} — {q} ad. / {money(s)} {cur}")
    return out


def add(prods, name, q, s):
    a = prods.setdefault(name or "?", [0, 0.0])
    a[0] += q
    a[1] += s


# ---------------- KASPI ----------------
def kaspi(d1, d2):
    if not KASPI:
        return []
    h = {"X-Auth-Token": KASPI, "Content-Type": "application/vnd.api+json",
         "Accept": "application/vnd.api+json"}
    base = "https://kaspi.kz/shop/api/v2/"
    try:
        orders, errs = {}, []
        # Kaspi tarih filtresi max 14 gun -> parcala
        a = d1
        while a <= d2:
            b = min(a + timedelta(days=13), d2)
            ms1 = int(a.timestamp() * 1000)
            ms2 = int((b + timedelta(days=1)).timestamp() * 1000) - 1
            for stt in ["NEW", "SIGN_REQUIRED", "PICKUP", "DELIVERY", "KASPI_DELIVERY", "ARCHIVE"]:
                page = 0
                try:
                    while True:
                        d = get(base + f"orders?page[number]={page}&page[size]=100&filter[orders][state]={stt}"
                                f"&filter[orders][creationDate][$ge]={ms1}&filter[orders][creationDate][$le]={ms2}",
                                h, timeout=20)
                        for o in d.get("data") or []:
                            orders[o["id"]] = o.get("attributes") or {}
                        if page + 1 >= int((d.get("meta") or {}).get("pageCount") or 1):
                            break
                        page += 1
                except HTTPErr as e:
                    errs.append(f"{stt}: {e}")
                except Exception as e:
                    return ["", "🔴 <b>Kaspi</b>", f"⚠️ bağlantı yok ({html.escape(str(e))[:100]})"]
            a = b + timedelta(days=1)
        bad = {"CANCELLED", "CANCELLING", "RETURNED", "KASPI_DELIVERY_RETURN_REQUESTED"}
        prods, total, cnt, qty = {}, 0.0, 0, 0
        for oid, at in orders.items():
            if at.get("status") in bad:
                continue
            cnt += 1
            total += float(at.get("totalPrice") or 0)
            for e in get(base + f"orders/{oid}/entries", h, timeout=20).get("data") or []:
                ea = e.get("attributes") or {}
                off = ea.get("offer") or {}
                q = int(ea.get("quantity") or 1)
                qty += q
                add(prods, off.get("name") or off.get("code"), q,
                    float(ea.get("totalPrice") or (ea.get("basePrice") or 0) * q))
        out = block("🔴 <b>Kaspi</b>", cnt, qty, total, prods)
        if errs and not orders:
            out.append("⚠️ " + html.escape(errs[0])[:150])
        print("Kaspi errors:", errs)
        return out
    except Exception as e:
        return ["", f"🔴 Kaspi: veri alınamadı ({html.escape(str(e))[:100]})"]


# ---------------- FLIP ----------------
def flip(d1, d2, today):
    if not FLIP:
        return []
    h = {"Authorization": FLIP, "Accept": "application/json"}

    def fl(path):
        return get("https://partner.flip.kz/api/v1/" + path, h)

    def sales(a, b):
        rows, page = [], 1
        while True:
            st = fl(f"statistics/sales?dateFrom={a}&dateTo={b}&include=items&limit=500&page={page}")
            it = st.get("items") or {}
            rows += it.get("rows") or []
            if page >= int((it.get("pagination") or {}).get("pages") or 1):
                break
            page += 1
        return rows
    try:
        prods, total, qty, orders, ret = {}, 0.0, 0, set(), 0
        for r in sales(d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")):
            if r.get("type") == "sale":
                q = int(r.get("cnt") or 1)
                qty += q
                total += float(r.get("sellingPrice") or 0) * q
                orders.add(r.get("order"))
                add(prods, r.get("name"), q, float(r.get("sellingPrice") or 0) * q)
            elif r.get("type") == "refund":
                ret += 1
        extra = [f"İade: {ret}"] if ret else []
        # bekleyen siparisler sadece gunluk raporda
        if today:
            names = {}
            for r in sales((d2 - timedelta(days=365)).strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")):
                for c in str(r.get("supplierCodes") or "").replace(";", ",").split(","):
                    if c.strip():
                        names[c.strip()] = r.get("name")
            pend, psum, page = {}, 0.0, 1
            while True:
                od = fl(f"orders?page={page}&limit=100")
                for g in od.get("data") or []:
                    for it in g.get("items") or []:
                        codes = it.get("partnerCodes") or []
                        n = next((names[c] for c in codes if c in names), None) or ", ".join(codes)
                        pend[n] = pend.get(n, 0) + 1
                        psum += float(it.get("price") or 0)
                pg = od["meta"][0]["pagination"][0] if od.get("meta") else {}
                if page >= int(pg.get("pages") or 1):
                    break
                page += 1
            extra.append(f"Bekleyen sipariş: <b>{sum(pend.values())}</b> adet ({money(psum)} ₸)")
            for n, q in sorted(pend.items(), key=lambda x: -x[1]):
                extra.append(f"  ⏳ {html.escape(n)} — {q}")
            if prods:
                extra.append("Teslim edilen:")
        return block("🟣 <b>Flip</b>", len(orders), qty, total, prods, extra=extra)
    except Exception as e:
        return ["", f"🟣 Flip: veri alınamadı ({html.escape(str(e))[:100]})"]


# ---------------- WILDBERRIES ----------------
def wildberries(d1, d2):
    if not WB:
        return []
    try:
        h = {"Authorization": WB, "Accept": "application/json"}
        url = "https://statistics-api.wildberries.ru/api/v1/supplier/orders?dateFrom="
        if d1.date() == d2.date():
            rows = get(url + d1.strftime("%Y-%m-%d") + "&flag=1", h, retry429=True) or []
        else:
            rows = get(url + d1.strftime("%Y-%m-%d"), h, retry429=True) or []
        a, b = d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")
        seen, prods, total, qty, canc = set(), {}, 0.0, 0, 0
        for o in rows:
            if not (a <= str(o.get("date", ""))[:10] <= b):
                continue
            key = o.get("srid") or id(o)
            if key in seen:
                continue
            seen.add(key)
            if o.get("isCancel"):
                canc += 1
                continue
            p = float(o.get("priceWithDisc") or o.get("finishedPrice") or 0)
            qty += 1
            total += p
            n = " ".join(x for x in [o.get("subject"), o.get("brand"), o.get("supplierArticle")] if x) or str(o.get("nmId"))
            add(prods, n, 1, p)
        print("WB sample:", json.dumps(rows[:1], ensure_ascii=False)[:600])
        extra = [f"İptal: {canc}"] if canc else []
        return block("🟪 <b>Wildberries</b>", qty, qty, total, prods, cur="", extra=extra)
    except Exception as e:
        return ["", f"🟪 Wildberries: veri alınamadı ({html.escape(str(e))[:300]})"]


# ---------------- SHOPIFY ----------------
def shopify(d1, d2):
    if not (SH_ID and SH_SEC):
        return []
    try:
        tb = urllib.parse.urlencode({"grant_type": "client_credentials",
                                     "client_id": SH_ID, "client_secret": SH_SEC}).encode()
        tok = get("https://orzax-kz.myshopify.com/admin/oauth/access_token", {}, 30, tb)["access_token"]
    except Exception as e:
        return ["", f"🟢 Shopify: giriş yapılamadı ({html.escape(str(e))[:250]})"]
    try:
        q = """query($c:String,$q:String){orders(first:100,after:$c,query:$q){
          pageInfo{hasNextPage endCursor}
          nodes{cancelledAt currentTotalPriceSet{shopMoney{amount}}
            lineItems(first:50){nodes{name quantity
              discountedTotalSet{shopMoney{amount}}}}}}}"""
        qs = f"created_at:>={d1.isoformat()} created_at:<{(d2 + timedelta(days=1)).isoformat()}"
        prods, total, cnt, qty, cursor = {}, 0.0, 0, 0, None
        while True:
            body = json.dumps({"query": q, "variables": {"c": cursor, "q": qs}}).encode()
            res = get("https://orzax-kz.myshopify.com/admin/api/2025-01/graphql.json",
                      {"X-Shopify-Access-Token": tok, "Content-Type": "application/json"}, 30, body)
            od = res["data"]["orders"]
            for o in od["nodes"]:
                if o.get("cancelledAt"):
                    continue
                cnt += 1
                total += float(o["currentTotalPriceSet"]["shopMoney"]["amount"])
                for li in o["lineItems"]["nodes"]:
                    qty += li["quantity"]
                    add(prods, li["name"], li["quantity"],
                        float(((li.get("discountedTotalSet") or {}).get("shopMoney") or {}).get("amount") or 0))
            if not od["pageInfo"]["hasNextPage"]:
                break
            cursor = od["pageInfo"]["endCursor"]
        return block("🟢 <b>Shopify (orzax.kz)</b>", cnt, qty, total, prods)
    except Exception as e:
        return ["", f"🟢 Shopify: veri alınamadı ({html.escape(str(e))[:100]})"]


# ---------------- RAPOR ----------------
ALL = ("kaspi", "shopify", "wb", "flip")


def report(d1, d2, plats=ALL):
    today = d1.date() == d2.date() == datetime.now(TZ).date()
    title = d1.strftime("%d.%m.%Y") if d1.date() == d2.date() else \
        f"{d1.strftime('%d.%m.%Y')} – {d2.strftime('%d.%m.%Y')}"
    lines = [f"📊 <b>Satış raporu — {title}</b>"]
    if "kaspi" in plats:
        lines += kaspi(d1, d2)
    if "shopify" in plats:
        lines += shopify(d1, d2)
    if "wb" in plats:
        lines += wildberries(d1, d2)
    if "flip" in plats:
        lines += flip(d1, d2, today)
    return lines


def send(lines, chat=TG_CHAT):
    chunks, buf = [], ""
    for ln in lines:
        if len(buf) + len(ln) + 1 > 3900:
            chunks.append(buf)
            buf = ""
        buf += ln + "\n"
    chunks.append(buf)
    for c in chunks:
        if c.strip():
            data = urllib.parse.urlencode({"chat_id": chat, "text": c, "parse_mode": "HTML"}).encode()
            urllib.request.urlopen(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=data, timeout=30)
    print("\n".join(lines))


def day0(d):
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


HELP = ("Komutlar:\n/bugun — bugün\n/dun — dün\n/hafta — son 7 gün\n/ay — bu ay\n"
        "/gecenay — geçen ay\n/rapor 01.11.2026 30.11.2026 — tarih aralığı\n/rapor 15.11.2026 — tek gün\n\nTek platform: başına /wb, /kaspi, /flip veya /shopify yaz\n/wb — son 30 gün WB\n/wb ay, /wb gecenay, /wb 01.11.2026 30.11.2026")


def parse(text):
    t = text.strip().lower().split("@")[0] if text.strip().startswith("/") else text.strip().lower()
    t = re.sub(r"^/?(wb|wildberries|kaspi|shopify|shop|flip)\b\s*", "", t).strip()
    if t and not t.startswith("/") and t.split()[0] in ("ay", "bugun", "bugün", "dun", "dün", "hafta", "gecenay", "geçenay"):
        t = "/" + t
    now = datetime.now(TZ)
    td = day0(now)
    dates = re.findall(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", text)
    if dates:
        ds = [datetime(int(y), int(m), int(d), tzinfo=TZ) for d, m, y in dates]
        return min(ds), max(ds)
    if t.startswith(("/bugun", "/bugün", "bugün", "bugun")):
        return td, td
    if t.startswith(("/dun", "/dün", "dün", "dun")):
        return td - timedelta(days=1), td - timedelta(days=1)
    if t.startswith(("/hafta", "hafta")):
        return td - timedelta(days=6), td
    if t.startswith(("/gecenay", "/geçenay", "geçen ay", "gecen ay")):
        first = td.replace(day=1)
        last = first - timedelta(days=1)
        return last.replace(day=1), last
    if t.startswith(("/ay", "ay", "aylık", "aylik")):
        return td.replace(day=1), td
    return None


def poll():
    base = f"https://api.telegram.org/bot{TG_TOKEN}/"
    upd = json.load(urllib.request.urlopen(base + "getUpdates?timeout=0", timeout=30)).get("result") or []
    if not upd:
        return
    # okundu olarak isaretle
    urllib.request.urlopen(base + f"getUpdates?offset={upd[-1]['update_id'] + 1}&timeout=0", timeout=30)
    for u in upd:
        m = u.get("message") or u.get("channel_post") or {}
        chat = str((m.get("chat") or {}).get("id"))
        text = m.get("text") or ""
        if chat != TG_CHAT or not text:
            continue
        if text.strip().lower().startswith(("/start", "/yardim", "/yardım", "/help")):
            send([HELP], chat)
            continue
        low = text.lower()
        plats = tuple(p for p, rx in [("kaspi", r"kaspi"), ("shopify", r"shop"),
                                      ("wb", r"\bwb\b|wildberries"), ("flip", r"flip")]
                      if re.search(rx, low)) or ALL
        rng = parse(text)
        if not rng and plats != ALL:
            td = day0(datetime.now(TZ))
            rng = (td - timedelta(days=29), td)
        if not rng:
            continue
        send(["⏳ Rapor hazırlanıyor..."], chat)
        send(report(*rng, plats), chat)


if __name__ == "__main__":
    if os.environ.get("MODE") == "poll":
        poll()
    else:
        d = day0(datetime.now(TZ))
        send(report(d, d))
import html, json, os, re, sys, time, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timedelta, timezone

TG_TOKEN = os.environ["TELEGRAM_TOKEN"]
TG_CHAT = str(os.environ["TELEGRAM_CHAT_ID"])
KASPI = os.environ.get("KASPI_TOKEN")
FLIP = os.environ.get("FLIP_TOKEN")
WB = os.environ.get("WB_TOKEN")
SH_ID, SH_SEC = os.environ.get("SHOPIFY_CLIENT_ID"), os.environ.get("SHOPIFY_CLIENT_SECRET")
TZ = timezone(timedelta(hours=5))  # Almaty
UA = "Mozilla/5.0"


class HTTPErr(Exception):
    pass


def get(url, headers, timeout=60, data=None, retry429=False):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")
        if "<" in body[:50]:
            body = re.sub(r"(?s)<(script|style|head).*?</\1>", " ", body)
            body = re.sub(r"<[^>]+>", " ", body)
        body = re.sub(r"\s+", " ", body).strip()[:300]
        if e.code == 429 and retry429:
            try:
                wait = int(float(e.headers.get("X-RateLimit-Retry") or e.headers.get("Retry-After") or 65))
            except Exception:
                wait = 65
            print("429, bekleniyor:", wait, "sn")
            time.sleep(min(max(wait, 5), 180) + 2)
            return get(url, headers, timeout, data, retry429 - 1 if retry429 is not True else 2)
        raise HTTPErr(f"HTTP {e.code}: {body}")


def money(x):
    return f"{int(round(x)):,}".replace(",", " ")


def block(title, cnt, qty, total, prods, cur="₸", extra=None):
    out = ["", f"{title}",
           f"Sipariş: <b>{cnt}</b> | Ürün: <b>{qty}</b> adet",
           f"Tutar: <b>{money(total)}</b> {cur}"]
    if extra:
        out += extra
    for n, (q, s) in sorted(prods.items(), key=lambda x: -x[1][0]):
        out.append(f"• {html.escape(str(n))} — {q} ad. / {money(s)} {cur}")
    return out


def add(prods, name, q, s):
    a = prods.setdefault(name or "?", [0, 0.0])
    a[0] += q
    a[1] += s


# ---------------- KASPI ----------------
def kaspi(d1, d2):
    if not KASPI:
        return []
    h = {"X-Auth-Token": KASPI, "Content-Type": "application/vnd.api+json",
         "Accept": "application/vnd.api+json"}
    base = "https://kaspi.kz/shop/api/v2/"
    try:
        orders, errs = {}, []
        # Kaspi tarih filtresi max 14 gun -> parcala
        a = d1
        while a <= d2:
            b = min(a + timedelta(days=13), d2)
            ms1 = int(a.timestamp() * 1000)
            ms2 = int((b + timedelta(days=1)).timestamp() * 1000) - 1
            for stt in ["NEW", "SIGN_REQUIRED", "PICKUP", "DELIVERY", "KASPI_DELIVERY", "ARCHIVE"]:
                page = 0
                try:
                    while True:
                        d = get(base + f"orders?page[number]={page}&page[size]=100&filter[orders][state]={stt}"
                                f"&filter[orders][creationDate][$ge]={ms1}&filter[orders][creationDate][$le]={ms2}",
                                h, timeout=20)
                        for o in d.get("data") or []:
                            orders[o["id"]] = o.get("attributes") or {}
                        if page + 1 >= int((d.get("meta") or {}).get("pageCount") or 1):
                            break
                        page += 1
                except HTTPErr as e:
                    errs.append(f"{stt}: {e}")
                except Exception as e:
                    return ["", "🔴 <b>Kaspi</b>", f"⚠️ bağlantı yok ({html.escape(str(e))[:100]})"]
            a = b + timedelta(days=1)
        bad = {"CANCELLED", "CANCELLING", "RETURNED", "KASPI_DELIVERY_RETURN_REQUESTED"}
        prods, total, cnt, qty = {}, 0.0, 0, 0
        for oid, at in orders.items():
            if at.get("status") in bad:
                continue
            cnt += 1
            total += float(at.get("totalPrice") or 0)
            for e in get(base + f"orders/{oid}/entries", h, timeout=20).get("data") or []:
                ea = e.get("attributes") or {}
                off = ea.get("offer") or {}
                q = int(ea.get("quantity") or 1)
                qty += q
                add(prods, off.get("name") or off.get("code"), q,
                    float(ea.get("totalPrice") or (ea.get("basePrice") or 0) * q))
        out = block("🔴 <b>Kaspi</b>", cnt, qty, total, prods)
        if errs and not orders:
            out.append("⚠️ " + html.escape(errs[0])[:150])
        print("Kaspi errors:", errs)
        return out
    except Exception as e:
        return ["", f"🔴 Kaspi: veri alınamadı ({html.escape(str(e))[:100]})"]


# ---------------- FLIP ----------------
def flip(d1, d2, today):
    if not FLIP:
        return []
    h = {"Authorization": FLIP, "Accept": "application/json"}

    def fl(path):
        return get("https://partner.flip.kz/api/v1/" + path, h)

    def sales(a, b):
        rows, page = [], 1
        while True:
            st = fl(f"statistics/sales?dateFrom={a}&dateTo={b}&include=items&limit=500&page={page}")
            it = st.get("items") or {}
            rows += it.get("rows") or []
            if page >= int((it.get("pagination") or {}).get("pages") or 1):
                break
            page += 1
        return rows
    try:
        prods, total, qty, orders, ret = {}, 0.0, 0, set(), 0
        for r in sales(d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")):
            if r.get("type") == "sale":
                q = int(r.get("cnt") or 1)
                qty += q
                total += float(r.get("sellingPrice") or 0) * q
                orders.add(r.get("order"))
                add(prods, r.get("name"), q, float(r.get("sellingPrice") or 0) * q)
            elif r.get("type") == "refund":
                ret += 1
        extra = [f"İade: {ret}"] if ret else []
        # bekleyen siparisler sadece gunluk raporda
        if today:
            names = {}
            for r in sales((d2 - timedelta(days=365)).strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")):
                for c in str(r.get("supplierCodes") or "").replace(";", ",").split(","):
                    if c.strip():
                        names[c.strip()] = r.get("name")
            pend, psum, page = {}, 0.0, 1
            while True:
                od = fl(f"orders?page={page}&limit=100")
                for g in od.get("data") or []:
                    for it in g.get("items") or []:
                        codes = it.get("partnerCodes") or []
                        n = next((names[c] for c in codes if c in names), None) or ", ".join(codes)
                        pend[n] = pend.get(n, 0) + 1
                        psum += float(it.get("price") or 0)
                pg = od["meta"][0]["pagination"][0] if od.get("meta") else {}
                if page >= int(pg.get("pages") or 1):
                    break
                page += 1
            extra.append(f"Bekleyen sipariş: <b>{sum(pend.values())}</b> adet ({money(psum)} ₸)")
            for n, q in sorted(pend.items(), key=lambda x: -x[1]):
                extra.append(f"  ⏳ {html.escape(n)} — {q}")
            if prods:
                extra.append("Teslim edilen:")
        return block("🟣 <b>Flip</b>", len(orders), qty, total, prods, extra=extra)
    except Exception as e:
        return ["", f"🟣 Flip: veri alınamadı ({html.escape(str(e))[:100]})"]


# ---------------- WILDBERRIES ----------------
def wildberries(d1, d2):
    if not WB:
        return []
    try:
        h = {"Authorization": WB, "Accept": "application/json"}
        url = "https://statistics-api.wildberries.ru/api/v1/supplier/orders?dateFrom="
        if d1.date() == d2.date():
            rows = get(url + d1.strftime("%Y-%m-%d") + "&flag=1", h, retry429=True) or []
        else:
            rows = get(url + d1.strftime("%Y-%m-%d"), h, retry429=True) or []
        a, b = d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")
        seen, prods, total, qty, canc = set(), {}, 0.0, 0, 0
        for o in rows:
            if not (a <= str(o.get("date", ""))[:10] <= b):
                continue
            key = o.get("srid") or id(o)
            if key in seen:
                continue
            seen.add(key)
            if o.get("isCancel"):
                canc += 1
                continue
            p = float(o.get("priceWithDisc") or o.get("finishedPrice") or 0)
            qty += 1
            total += p
            n = " ".join(x for x in [o.get("subject"), o.get("brand"), o.get("supplierArticle")] if x) or str(o.get("nmId"))
            add(prods, n, 1, p)
        print("WB sample:", json.dumps(rows[:1], ensure_ascii=False)[:600])
        extra = [f"İptal: {canc}"] if canc else []
        return block("🟪 <b>Wildberries</b>", qty, qty, total, prods, cur="", extra=extra)
    except Exception as e:
        return ["", f"🟪 Wildberries: veri alınamadı ({html.escape(str(e))[:300]})"]


# ---------------- SHOPIFY ----------------
def shopify(d1, d2):
    if not (SH_ID and SH_SEC):
        return []
    try:
        tb = urllib.parse.urlencode({"grant_type": "client_credentials",
                                     "client_id": SH_ID, "client_secret": SH_SEC}).encode()
        tok = get("https://orzax-kz.myshopify.com/admin/oauth/access_token", {}, 30, tb)["access_token"]
    except Exception as e:
        return ["", f"🟢 Shopify: giriş yapılamadı ({html.escape(str(e))[:250]})"]
    try:
        q = """query($c:String,$q:String){orders(first:100,after:$c,query:$q){
          pageInfo{hasNextPage endCursor}
          nodes{cancelledAt currentTotalPriceSet{shopMoney{amount}}
            lineItems(first:50){nodes{name quantity
              discountedTotalSet{shopMoney{amount}}}}}}}"""
        qs = f"created_at:>={d1.isoformat()} created_at:<{(d2 + timedelta(days=1)).isoformat()}"
        prods, total, cnt, qty, cursor = {}, 0.0, 0, 0, None
        while True:
            body = json.dumps({"query": q, "variables": {"c": cursor, "q": qs}}).encode()
            res = get("https://orzax-kz.myshopify.com/admin/api/2025-01/graphql.json",
                      {"X-Shopify-Access-Token": tok, "Content-Type": "application/json"}, 30, body)
            od = res["data"]["orders"]
            for o in od["nodes"]:
                if o.get("cancelledAt"):
                    continue
                cnt += 1
                total += float(o["currentTotalPriceSet"]["shopMoney"]["amount"])
                for li in o["lineItems"]["nodes"]:
                    qty += li["quantity"]
                    add(prods, li["name"], li["quantity"],
                        float(((li.get("discountedTotalSet") or {}).get("shopMoney") or {}).get("amount") or 0))
            if not od["pageInfo"]["hasNextPage"]:
                break
            cursor = od["pageInfo"]["endCursor"]
        return block("🟢 <b>Shopify (orzax.kz)</b>", cnt, qty, total, prods)
    except Exception as e:
        return ["", f"🟢 Shopify: veri alınamadı ({html.escape(str(e))[:100]})"]


# ---------------- RAPOR ----------------
def report(d1, d2):
    today = d1.date() == d2.date() == datetime.now(TZ).date()
    title = d1.strftime("%d.%m.%Y") if d1.date() == d2.date() else \
        f"{d1.strftime('%d.%m.%Y')} – {d2.strftime('%d.%m.%Y')}"
    lines = [f"📊 <b>Satış raporu — {title}</b>"]
    lines += kaspi(d1, d2)
    lines += shopify(d1, d2)
    lines += wildberries(d1, d2)
    lines += flip(d1, d2, today)
    return lines


def send(lines, chat=TG_CHAT):
    chunks, buf = [], ""
    for ln in lines:
        if len(buf) + len(ln) + 1 > 3900:
            chunks.append(buf)
            buf = ""
        buf += ln + "\n"
    chunks.append(buf)
    for c in chunks:
        if c.strip():
            data = urllib.parse.urlencode({"chat_id": chat, "text": c, "parse_mode": "HTML"}).encode()
            urllib.request.urlopen(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=data, timeout=30)
    print("\n".join(lines))


def day0(d):
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


HELP = ("Komutlar:\n/bugun — bugün\n/dun — dün\n/hafta — son 7 gün\n/ay — bu ay\n"
        "/gecenay — geçen ay\n/rapor 01.11.2026 30.11.2026 — tarih aralığı\n/rapor 15.11.2026 — tek gün")


def parse(text):
    t = text.strip().lower().split("@")[0] if text.strip().startswith("/") else text.strip().lower()
    now = datetime.now(TZ)
    td = day0(now)
    dates = re.findall(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", text)
    if dates:
        ds = [datetime(int(y), int(m), int(d), tzinfo=TZ) for d, m, y in dates]
        return min(ds), max(ds)
    if t.startswith(("/bugun", "/bugün", "bugün", "bugun")):
        return td, td
    if t.startswith(("/dun", "/dün", "dün", "dun")):
        return td - timedelta(days=1), td - timedelta(days=1)
    if t.startswith(("/hafta", "hafta")):
        return td - timedelta(days=6), td
    if t.startswith(("/gecenay", "/geçenay", "geçen ay", "gecen ay")):
        first = td.replace(day=1)
        last = first - timedelta(days=1)
        return last.replace(day=1), last
    if t.startswith(("/ay", "ay", "aylık", "aylik")):
        return td.replace(day=1), td
    return None


def poll():
    base = f"https://api.telegram.org/bot{TG_TOKEN}/"
    upd = json.load(urllib.request.urlopen(base + "getUpdates?timeout=0", timeout=30)).get("result") or []
    if not upd:
        return
    # okundu olarak isaretle
    urllib.request.urlopen(base + f"getUpdates?offset={upd[-1]['update_id'] + 1}&timeout=0", timeout=30)
    for u in upd:
        m = u.get("message") or u.get("channel_post") or {}
        chat = str((m.get("chat") or {}).get("id"))
        text = m.get("text") or ""
        if chat != TG_CHAT or not text:
            continue
        if text.strip().lower().startswith(("/start", "/yardim", "/yardım", "/help")):
            send([HELP], chat)
            continue
        rng = parse(text)
        if not rng:
            continue
        send(["⏳ Rapor hazırlanıyor..."], chat)
        send(report(*rng), chat)


if __name__ == "__main__":
    if os.environ.get("MODE") == "poll":
        poll()
    else:
        d = day0(datetime.now(TZ))
        send(report(d, d))
