import difflib, html, json, os, re, sys, time, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timedelta, timezone

TG_TOKEN = os.environ["TELEGRAM_TOKEN"]
TG_CHAT = str(os.environ["TELEGRAM_CHAT_ID"])
GROUPS = ["-5390449716"]  # Orzax rapor grubu
ALLOWED = {TG_CHAT, *GROUPS}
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
            if wait > 180:
                until = (datetime.now(TZ) + timedelta(seconds=wait)).strftime("%H:%M")
                raise HTTPErr(f"WB limiti dolu, {until}'den sonra tekrar dene")
            time.sleep(max(wait, 5) + 2)
            return get(url, headers, timeout, data, retry429 - 1 if retry429 is not True else 2)
        raise HTTPErr(f"HTTP {e.code}: {body}")


def money(x):
    return f"{int(round(x)):,}".replace(",", " ")


DATA = []  # html rapor icin platform bloklari


def block(title, cnt, qty, total, prods, cur="₸", extra=None):
    DATA.append({"plat": re.sub(r"<[^>]+>", "", title).strip(), "cnt": cnt, "qty": qty,
                 "total": total, "cur": cur, "prods": {k: list(v) for k, v in prods.items()},
                 "extra": [re.sub(r"<[^>]+>", "", x) for x in (extra or [])]})
    out = ["", f"{title}",
           f"Sipariş: <b>{cnt}</b> | Ürün: <b>{qty}</b> adet",
           f"Tutar: <b>{money(total)}</b> {cur}"]
    if extra:
        out += extra
    top = sorted(prods.items(), key=lambda x: -x[1][0])
    for n, (q, s) in top[:5]:
        out.append(f"• {html.escape(str(n))} — {q} ad. / {money(s)} {cur}")
    if len(top) > 5:
        out.append(f"… +{len(top) - 5} ürün (tamamı HTML raporda)")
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
        bad = {"CANCELLED", "CANCELLING", "RETURNED", "KASPI_DELIVERY_RETURN_REQUESTED", "RETURN_ACCEPTED_BY_MERCHANT"}
        prods, total, cnt, qty = {}, 0.0, 0, 0
        # sadece tamamlanan: para geldi + musteriye teslim edildi
        good = [oid for oid, at in orders.items() if at.get("status") == "COMPLETED"]
        pend = [at for at in orders.values() if at.get("status") not in bad and at.get("status") != "COMPLETED"]
        print("Kaspi siparis:", len(orders), "tamamlanan:", len(good), "devam eden:", len(pend), flush=True)
        for oid in good:
            cnt += 1
            total += float(orders[oid].get("totalPrice") or 0)

        def ent(oid):
            for i in range(3):
                try:
                    return get(base + f"orders/{oid}/entries", h, timeout=20).get("data") or []
                except Exception:
                    time.sleep(1 + i)
            return None
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(12) as ex:
            res = list(ex.map(ent, good))
        miss = sum(1 for r in res if r is None)
        print("Kaspi entries bitti, eksik:", miss, flush=True)
        if miss:
            errs.append(f"{miss} siparişin ürün detayı alınamadı")
        for es in res:
            for e in es or []:
                ea = e.get("attributes") or {}
                off = ea.get("offer") or {}
                q = int(ea.get("quantity") or 1)
                qty += q
                add(prods, off.get("name") or off.get("code"), q,
                    float(ea.get("totalPrice") or (ea.get("basePrice") or 0) * q))
        extra = ["<i>Sadece tamamlanan (ödendi + teslim edildi)</i>"]
        if pend:
            extra.append(f"<i>Devam eden (dahil değil): {len(pend)} sipariş / "
                         f"{money(sum(float(a.get('totalPrice') or 0) for a in pend))} ₸</i>")
        out = block("🔴 <b>Kaspi</b>", cnt, qty, total, prods, extra=extra)
        if errs and (not orders or "detayı" in errs[-1]):
            out.append("⚠️ " + html.escape(errs[-1])[:150])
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
def _flat(o, path=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield from _flat(v, path + "/" + str(k))
    elif isinstance(o, list):
        return
    else:
        yield path, o


def _pick(item, keys, avoid=("past", "previous", "comparison", "dynamic")):
    for p, v in _flat(item):
        k = p.rsplit("/", 1)[-1]
        if k in keys and isinstance(v, (int, float)) and not any(a in p.lower() for a in avoid):
            return v
    return None


def _items(js):
    # nmId iceren kayitlarin listesini bul
    if isinstance(js, list):
        if js and isinstance(js[0], dict) and any(
                k in json.dumps(js[0])[:3000] for k in ('"nmId"', '"nmID"')):
            return js
        for x in js:
            r = _items(x)
            if r:
                return r
    elif isinstance(js, dict):
        for v in js.values():
            r = _items(v)
            if r:
                return r
    return []


def wb_analytics(d1, d2):
    h = {"Authorization": WB, "Content-Type": "application/json", "Accept": "application/json"}
    host = "https://seller-analytics-api.wildberries.ru"
    rows = []
    try:
        off = 0
        while off < 5000:
            body = json.dumps({"selectedPeriod": {"start": d1.strftime("%Y-%m-%d"), "end": d2.strftime("%Y-%m-%d")},
                               "limit": 100, "offset": off}).encode()
            js = get(host + "/api/analytics/v3/sales-funnel/products", h, 60, body, retry429=True)
            if off == 0:
                print("WB analytics v3 sample:", json.dumps(js, ensure_ascii=False)[:800])
            it = _items(js)
            rows += it
            if len(it) < 100:
                break
            off += 100
    except HTTPErr as e:
        if "404" not in str(e):
            raise
        page = 1
        while page < 50:
            body = json.dumps({"period": {"begin": d1.strftime("%Y-%m-%d 00:00:00"),
                                          "end": d2.strftime("%Y-%m-%d 23:59:59")}, "page": page}).encode()
            js = get(host + "/api/v2/nm-report/detail", h, 60, body, retry429=True)
            rows += _items(js)
            if not ((js.get("data") or {}).get("isNextPage")):
                break
            page += 1
    prods, total, qty = {}, 0.0, 0
    for r in rows:
        q = _pick(r, ("orderCount", "ordersCount")) or 0
        sm = _pick(r, ("orderSum", "ordersSumRub")) or 0
        if not q:
            continue
        n = " ".join(str(x) for x in [_pick_s(r, ("title", "name")), _pick_s(r, ("vendorCode",))] if x) \
            or str(_pick(r, ("nmId", "nmID")))
        qty += int(q)
        total += float(sm)
        add(prods, n, int(q), float(sm))
    return block("🟪 <b>Wildberries</b> (analitik)", qty, qty, total, prods, cur="₽")


def _pick_s(item, keys):
    for p, v in _flat(item):
        if p.rsplit("/", 1)[-1] in keys and isinstance(v, str) and v:
            return v
    return None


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
        print("WB statistics hata:", e)
        try:
            return wb_analytics(d1, d2)
        except Exception as e2:
            return ["", f"🟪 Wildberries: veri alınamadı ({html.escape(str(e))[:200]})",
                    f"Analitik yedek: {html.escape(str(e2))[:200]}"]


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
          nodes{cancelledAt displayFinancialStatus
            currentTotalPriceSet{shopMoney{amount}}
            currentShippingPriceSet{shopMoney{amount}}
            lineItems(first:50){nodes{name quantity currentQuantity
              discountedTotalSet{shopMoney{amount}}}}}}}"""
        qs = f"created_at:>={d1.isoformat()} created_at:<{(d2 + timedelta(days=1)).isoformat()}"
        prods, total, ship, cnt, qty, cursor = {}, 0.0, 0.0, 0, 0, None
        bek_n, bek_t = 0, 0.0
        while True:
            body = json.dumps({"query": q, "variables": {"c": cursor, "q": qs}}).encode()
            res = get("https://orzax-kz.myshopify.com/admin/api/2025-01/graphql.json",
                      {"X-Shopify-Access-Token": tok, "Content-Type": "application/json"}, 30, body)
            od = res["data"]["orders"]
            for o in od["nodes"]:
                if o.get("cancelledAt"):
                    continue
                st = o.get("displayFinancialStatus") or ""
                tutar = float(o["currentTotalPriceSet"]["shopMoney"]["amount"])
                if st in ("PENDING", "AUTHORIZED", "PARTIALLY_PAID"):
                    bek_n += 1
                    bek_t += tutar
                    continue
                if st not in ("PAID", "PARTIALLY_REFUNDED") or tutar <= 0:
                    continue
                cnt += 1
                total += tutar
                ship += float(((o.get("currentShippingPriceSet") or {}).get("shopMoney") or {}).get("amount") or 0)
                for li in o["lineItems"]["nodes"]:
                    cq = li.get("currentQuantity")
                    if cq is None:
                        cq = li["quantity"]
                    if cq <= 0:
                        continue
                    lt = float(((li.get("discountedTotalSet") or {}).get("shopMoney") or {}).get("amount") or 0)
                    if li["quantity"]:
                        lt = lt * cq / li["quantity"]
                    qty += cq
                    add(prods, li["name"], cq, lt)
            if not od["pageInfo"]["hasNextPage"]:
                break
            cursor = od["pageInfo"]["endCursor"]
        extra = [f"Kargo hariç net: <b>{money(total - ship)}</b> ₸ (kargo {money(ship)} ₸)"]
        if bek_n:
            extra.append(f"<i>Ödeme bekleyen (dahil değil): {bek_n} sipariş / {money(bek_t)} ₸</i>")
        return block("🟢 <b>Shopify (orzax.kz) — ödenmiş</b>", cnt, qty, total, prods, extra=extra)
    except Exception as e:
        return ["", f"🟢 Shopify: veri alınamadı ({html.escape(str(e))[:100]})"]


# ---------------- RAPOR ----------------
ALL = ("kaspi", "shopify", "wb", "flip")


def report(d1, d2, plats=ALL):
    today = d1.date() == d2.date() == datetime.now(TZ).date()
    title = d1.strftime("%d.%m.%Y") if d1.date() == d2.date() else \
        f"{d1.strftime('%d.%m.%Y')} – {d2.strftime('%d.%m.%Y')}"
    DATA.clear()
    lines = [f"📊 <b>Satış raporu — {title}</b>"]
    if "kaspi" in plats:
        print("> kaspi", flush=True)
        lines += kaspi(d1, d2)
    if "shopify" in plats:
        print("> shopify", flush=True)
        lines += shopify(d1, d2)
    if "wb" in plats:
        print("> wb", flush=True)
        lines += wildberries(d1, d2)
    if "flip" in plats:
        print("> flip", flush=True)
        lines += flip(d1, d2, today)
    return lines

# ---------------- HTML RAPOR ----------------
TR = dict(zip("абвгдежзийклмнопрстуфхцчшщъыьэюяё", ["a","b","v","g","d","e","zh","z","i","y","k","l","m","n","o","p","r","s","t","u","f","h","ts","ch","sh","sch","","y","","e","yu","ya","e"]))
STOP = {"orzax","orzaks","ocean","oushen","okean","vitamin","vitaminy","vitamini","dlya","i","s","sht","ml","mg","me","iu","mkg","kapsul","kapsuly","kapsula","shipuchih","the","pishchevaya","dobavka","bad"}
def _tok(n):
    s = str(n or "").lower().replace("ё", "е")
    s = "".join(TR.get(c, c) for c in s)
    s = s.replace("+", " plus ")
    nums = set(re.findall(r"\d+", s))
    syn = {"spray": "sprey", "drops": "kapli", "damla": "kapli", "syrup": "sirop", "surup": "sirop", "tablets": "tabletok", "tablet": "tabletok"}
    words = [syn.get(w, w)[:5] for w in re.findall(r"[a-z]+", s) if w not in STOP and len(w) > 1]
    return set(words), nums
def similar(a, b):
    (wa, na), (wb, nb) = a, b
    if na and nb and na != nb:
        return False
    if not wa or not wb:
        return False
    j = len(wa & wb) / len(wa | wb)
    r = difflib.SequenceMatcher(None, " ".join(sorted(wa)), " ".join(sorted(wb))).ratio()
    return j >= 0.75 or r >= 0.9


def build_html(title, notes):
    e = html.escape
    css = """body{margin:0;font-family:-apple-system,Segoe UI,Roboto,sans-serif;background:#f5f6f8;color:#1f2430}
.w{max-width:960px;margin:auto;padding:20px 14px}h1{margin:0;font-size:22px}.s{color:#6b7280;margin:4px 0 16px}
.k{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}.c{background:#fff;border-radius:12px;padding:12px 14px;box-shadow:0 1px 2px #0001}
.c small{color:#6b7280}.c b{display:block;font-size:20px;margin-top:4px}.g b{color:#16a34a}
.p{background:#fff;border-radius:12px;padding:14px;margin-top:14px;box-shadow:0 1px 2px #0001;overflow-x:auto}
h2{font-size:17px;margin:0 0 10px}.m{color:#6b7280;font-size:13px;margin:-4px 0 10px}
table{width:100%;border-collapse:collapse;font-size:14px}th{text-align:left;color:#6b7280;font-weight:600;border-bottom:2px solid #e5e7eb;padding:6px 4px;white-space:nowrap}
td{padding:6px 4px;border-bottom:1px solid #eef0f3}td.n,th.n{text-align:right;white-space:nowrap}td.n{font-variant-numeric:tabular-nums}
tr.t td{font-weight:700;border-top:2px solid #e5e7eb;background:#f9fafb}.bar i{display:block;height:8px;background:#16a34a;border-radius:4px;min-width:2px}
.x{color:#6b7280;font-size:13px}.err{color:#b91c1c;font-size:13px}"""
    out = [f"<!DOCTYPE html><html lang='tr'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
           f"<title>Satış raporu {e(title)}</title><style>{css}</style></head><body><div class='w'>",
           f"<h1>📊 Satış raporu</h1><div class='s'>{e(title)} · Shopify sadece ödenmiş</div>"]
    tl = sum(d["total"] for d in DATA if d["cur"] == "₸")
    out.append("<div class='k'>" + f"<div class='c g'><small>Toplam (₸)</small><b>{money(tl)} ₸</b></div>"
               + f"<div class='c'><small>Sipariş</small><b>{sum(d['cnt'] for d in DATA)}</b></div>"
               + f"<div class='c'><small>Ürün</small><b>{sum(d['qty'] for d in DATA)} adet</b></div>"
               + "".join(f"<div class='c'><small>{e(d['plat'])}</small><b>{money(d['total'])} {e(d['cur'])}</b></div>" for d in DATA)
               + "</div>")
    for n in notes:
        out.append(f"<div class='err'>⚠️ {e(n)}</div>")
    for d in DATA:
        rows = sorted(d["prods"].items(), key=lambda x: -x[1][0])
        mx = max([q for _, (q, _) in rows] or [1]) or 1
        out.append(f"<div class='p'><h2>{e(d['plat'])}</h2><div class='m'>Sipariş {d['cnt']} · Ürün {d['qty']} adet · "
                   f"Tutar {money(d['total'])} {e(d['cur'])}</div>")
        for x in d["extra"]:
            out.append(f"<div class='x'>{e(x)}</div>")
        out.append("<table><tr><th>Ürün</th><th></th><th class='n'>Adet</th><th class='n'>Tutar</th></tr>")
        for n, (q, s) in rows:
            out.append(f"<tr><td>{e(str(n))}</td><td class='bar' style='width:22%'><i style='width:{q / mx * 100:.0f}%'></i></td>"
                       f"<td class='n'>{q}</td><td class='n'>{money(s)} {e(d['cur'])}</td></tr>")
        out.append(f"<tr class='t'><td>Toplam</td><td></td><td class='n'>{sum(q for _, (q, _) in rows)}</td>"
                   f"<td class='n'>{money(sum(s for _, (_, s) in rows))} {e(d['cur'])}</td></tr></table></div>")
    if DATA:
        plats = [d["plat"] for d in DATA]
        allp = sorted(((n, q, s, d) for d in DATA for n, (q, s) in d["prods"].items()), key=lambda x: -x[1])
        clus = []
        for n, q, s, d in allp:
            tk = _tok(n)
            r = next((c for c in clus if similar(c["tk"], tk)), None)
            if r is None:
                r = {"tk": tk, "names": {}, "q": {}, "s": 0.0, "ox": 0.0}
                clus.append(r)
            if True:
                r["names"][n] = r["names"].get(n, 0) + q
                r["q"][d["plat"]] = r["q"].get(d["plat"], 0) + q
                if d["cur"] == "₸":
                    r["s"] += s
                else:
                    r["ox"] += s
        rows = sorted(clus, key=lambda r: -sum(r["q"].values()))
        out.append("<div class='p'><h2>Toplam — tüm marketplace'ler (pivot)</h2>"
                   "<div class='m'>Benzer isimli ürünler otomatik birleştirildi (gri yazı = birleşen isimler). Tutar sütunu sadece ₸ platformların toplamı.</div>"
                   "<table><tr><th>Ürün</th>" + "".join(f"<th class='n'>{e(p.split(' (')[0].split(' —')[0])}</th>" for p in plats)
                   + "<th class='n'>Toplam adet</th><th class='n'>Tutar ₸</th></tr>")
        for r in rows:
            nm = max(r["names"].items(), key=lambda x: x[1])[0]
            oth = [x for x in r["names"] if x != nm]
            sub = f"<br><span class='x'>{e(' · '.join(map(str, oth)))}</span>" if oth else ""
            out.append(f"<tr><td>{e(str(nm))}{sub}</td>" + "".join(f"<td class='n'>{r['q'].get(p, '') or ''}</td>" for p in plats)
                       + f"<td class='n'><b>{sum(r['q'].values())}</b></td><td class='n'>{money(r['s'])}</td></tr>")
        out.append("<tr class='t'><td>TOPLAM</td>" + "".join(f"<td class='n'>{sum(r['q'].get(p, 0) for r in rows)}</td>" for p in plats)
                   + f"<td class='n'>{sum(sum(r['q'].values()) for r in rows)}</td><td class='n'>{money(sum(r['s'] for r in rows))}</td></tr></table></div>")
    out.append(f"<div class='x' style='margin-top:12px'>Oluşturuldu: {datetime.now(TZ).strftime('%d.%m.%Y %H:%M')}</div></div></body></html>")
    return "\n".join(out)


def send_doc(content, filename, chat, caption=""):
    bnd = "----orzax" + str(int(time.time() * 1000))
    parts = []
    for k, v in (("chat_id", chat), ("caption", caption)):
        parts.append(f"--{bnd}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    parts.append(f"--{bnd}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{filename}\"\r\n"
                 f"Content-Type: text/html; charset=utf-8\r\n\r\n".encode() + content.encode("utf-8") + b"\r\n")
    parts.append(f"--{bnd}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{TG_TOKEN}/sendDocument", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={bnd}"})
    urllib.request.urlopen(req, timeout=60)


def deliver(d1, d2, plats=ALL, chat=TG_CHAT):
    chats = chat if isinstance(chat, (list, tuple)) else [chat]
    lines = report(d1, d2, plats)
    title = d1.strftime("%d.%m.%Y") if d1.date() == d2.date() else \
        f"{d1.strftime('%d.%m.%Y')} – {d2.strftime('%d.%m.%Y')}"
    notes = [re.sub(r"<[^>]+>", "", x).strip() for x in lines
             if re.search(r"alınamadı|yapılamadı|⚠️", x)]
    doc = build_html(title, notes)
    fn = "rapor_" + d1.strftime("%Y%m%d") + ("" if d1.date() == d2.date() else "_" + d2.strftime("%Y%m%d")) + ".html"
    for c in chats:
        try:
            send(lines, c)
            send_doc(doc, fn, c, "📄 Detaylı rapor (dokun → tarayıcıda aç)")
        except Exception as ex:
            print("gonderilemedi", c, ex)
            try:
                send([f"⚠️ HTML rapor gönderilemedi: {html.escape(str(ex))[:150]}"], c)
            except Exception:
                pass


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


# ---------------- WB STOK ----------------
def wb_stocks(chat):
    h = {"Authorization": WB}
    rows, src = None, ""
    try:
        rows = get("https://statistics-api.wildberries.ru/api/v1/supplier/stocks?dateFrom=2019-06-20T00:00:00",
                   h, 90, retry429=True)
        src = "statistics"
    except Exception as e1:
        print("stocks v1 hata:", e1, flush=True)
        try:
            base = "https://seller-analytics-api.wildberries.ru/api/v1/warehouse_remains"
            tid = get(base + "?groupByNm=true&groupBySa=true&groupByBarcode=true", h, 60, retry429=True)["data"]["taskId"]
            for _ in range(30):
                time.sleep(10)
                st = get(f"{base}/tasks/{tid}/status", h, 30, retry429=True).get("data", {}).get("status")
                if st == "done":
                    break
            rem = get(f"{base}/tasks/{tid}/download", h, 120, retry429=True)
            rows = []
            for r in rem or []:
                for w in r.get("warehouses") or []:
                    nm = w.get("warehouseName") or ""
                    if nm.startswith(("В пути", "Всего")):
                        continue
                    rows.append({"nmId": r.get("nmId"), "supplierArticle": r.get("vendorCode"), "barcode": r.get("barcode"),
                                 "subject": r.get("subjectName"), "brand": r.get("brand"),
                                 "warehouseName": nm, "quantity": w.get("quantity") or 0,
                                 "inWayToClient": 0, "inWayFromClient": 0})
            src = "analitik"
        except Exception as e2:
            send([f"🟪 WB stok alınamadı.\nstocks: {html.escape(str(e1))[:200]}\nanalitik: {html.escape(str(e2))[:200]}"], chat)
            return
    # kart bilgisi: isim + raf omru
    cards = {}
    try:
        cur = {"limit": 100}
        while True:
            body = json.dumps({"settings": {"cursor": cur, "filter": {"withPhoto": -1}}}).encode()
            js = get("https://content-api.wildberries.ru/content/v2/get/cards/list", {**h, "Content-Type": "application/json"},
                     60, body, retry429=True)
            for c in js.get("cards") or []:
                life = ""
                for ch in c.get("characteristics") or []:
                    if "годност" in str(ch.get("name", "")).lower():
                        v = ch.get("value")
                        life = ", ".join(map(str, v)) if isinstance(v, list) else str(v)
                cards[c.get("nmID")] = {"title": c.get("title") or "", "life": life}
            cu = js.get("cursor") or {}
            if (cu.get("total") or 0) < 100:
                break
            cur = {"limit": 100, "updatedAt": cu.get("updatedAt"), "nmID": cu.get("nmID")}
    except Exception as e:
        print("cards hata:", e, flush=True)
    prods, whs = {}, {}
    for r in rows or []:
        k = r.get("nmId")
        p = prods.setdefault(k, {"art": r.get("supplierArticle") or "", "bc": set(), "q": 0, "to": 0, "back": 0, "wh": {},
                                 "name": (cards.get(k) or {}).get("title") or " ".join(
                                     x for x in [r.get("subject"), r.get("brand")] if x) or str(r.get("supplierArticle") or k)})
        if r.get("barcode"):
            p["bc"].add(str(r.get("barcode")))
        q = int(r.get("quantity") or 0)
        p["q"] += q
        p["to"] += int(r.get("inWayToClient") or 0)
        p["back"] += int(r.get("inWayFromClient") or 0)
        w = r.get("warehouseName") or "?"
        p["wh"][w] = p["wh"].get(w, 0) + q
        whs[w] = whs.get(w, 0) + q
    items = sorted(prods.items(), key=lambda x: -x[1]["q"])
    tq = sum(p["q"] for _, p in items)
    now = datetime.now(TZ).strftime("%d.%m.%Y %H:%M")
    lines = [f"🟪 <b>Wildberries stok — {now}</b>", f"Ürün: <b>{len(items)}</b> | Toplam stok: <b>{tq}</b> adet"]
    for w, q in sorted(whs.items(), key=lambda x: -x[1])[:6]:
        lines.append(f"🏬 {html.escape(w)}: {q}")
    zero = [p for _, p in items if p["q"] == 0]
    if zero:
        lines.append(f"⚠️ Stoğu biten: {len(zero)} ürün")
    for k, p in items[:8]:
        lines.append(f"• {html.escape(p['name'])[:60]} — {p['q']}")
    send(lines, chat)
    e = html.escape
    wl = [w for w, _ in sorted(whs.items(), key=lambda x: -x[1])]
    css = ("body{margin:0;font-family:-apple-system,Segoe UI,Roboto,sans-serif;background:#f5f6f8;color:#1f2430}"
           ".w{max-width:1200px;margin:auto;padding:20px 14px}.p{background:#fff;border-radius:12px;padding:14px;margin-top:14px;overflow-x:auto}"
           "table{width:100%;border-collapse:collapse;font-size:13px}th{text-align:left;color:#6b7280;border-bottom:2px solid #e5e7eb;padding:6px 4px;white-space:nowrap}"
           "td{padding:6px 4px;border-bottom:1px solid #eef0f3}td.n,th.n{text-align:right;white-space:nowrap}.z td{background:#fef2f2}.x{color:#6b7280;font-size:12px}"
           "tr.t td{font-weight:700;background:#f9fafb;border-top:2px solid #e5e7eb}")
    o = [f"<!DOCTYPE html><html lang='tr'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>WB stok {now}</title><style>{css}</style></head><body><div class='w'><h1>🟪 Wildberries stok</h1>"
         f"<div class='x'>{now} · {len(items)} ürün · {tq} adet · kaynak: {src}</div><div class='p'><table><tr><th>Ürün</th><th>Artikel</th>"
         f"<th>Barkod</th><th>Raf ömrü</th><th class='n'>Toplam</th><th class='n'>Müşteriye yolda</th><th class='n'>İade yolda</th>"
         + "".join(f"<th class='n'>{e(w)}</th>" for w in wl) + "</tr>"]
    for k, p in items:
        o.append(f"<tr class='{'z' if p['q'] == 0 else ''}'><td>{e(p['name'])}<br><span class='x'>nmID {k}</span></td><td>{e(str(p['art']))}</td>"
                 f"<td class='x'>{e(', '.join(sorted(p['bc'])))}</td><td>{e((cards.get(k) or {}).get('life') or '-')}</td>"
                 f"<td class='n'><b>{p['q']}</b></td><td class='n'>{p['to'] or ''}</td><td class='n'>{p['back'] or ''}</td>"
                 + "".join(f"<td class='n'>{p['wh'].get(w) or ''}</td>" for w in wl) + "</tr>")
    o.append(f"<tr class='t'><td>TOPLAM</td><td></td><td></td><td></td><td class='n'>{tq}</td>"
             f"<td class='n'>{sum(p['to'] for _, p in items)}</td><td class='n'>{sum(p['back'] for _, p in items)}</td>"
             + "".join(f"<td class='n'>{whs[w]}</td>" for w in wl) + "</tr></table></div>"
             "<div class='x' style='margin-top:10px'>Raf ömrü = WB kartındaki 'Срок годности' bilgisi. Parti bazında son kullanma tarihi WB API'de yok.</div>"
             "</div></body></html>")
    send_doc("\n".join(o), "wb_stok_" + datetime.now(TZ).strftime("%Y%m%d") + ".html", chat, "📦 WB stok detay")


def day0(d):
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


HELP = ("Komutlar:\n/bugun — bugün\n/dun — dün\n/hafta — son 7 gün\n/ay — bu ay\n"
        "/gecenay — geçen ay\n/rapor 01.11.2026 30.11.2026 — tarih aralığı\n/rapor 15.11.2026 — tek gün\n\nTek platform: başına /wb, /kaspi, /flip veya /shopify yaz\n/wb — son 30 gün WB\n/wb ay, /wb gecenay, /wb 01.11.2026 30.11.2026\n\n/wbstok — WB stokları (depo bazında)")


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


def handle(text, chat):
    if chat not in ALLOWED or not text:
        return
    text = re.sub(r"@\w+", "", text).strip()
    if text.strip().lower().startswith(("/start", "/yardim", "/yardım", "/help")):
        send([HELP], chat)
        return
    if re.match(r"^/?(wb ?stok|stok|wbstock)", text.strip().lower()):
        send(["⏳ WB stok hazırlanıyor..."], chat)
        wb_stocks(chat)
        return
    low = text.lower()
    plats = tuple(p for p, rx in [("kaspi", r"kaspi"), ("shopify", r"shop"),
                                  ("wb", r"\bwb\b|wildberries"), ("flip", r"flip")]
                  if re.search(rx, low)) or ALL
    rng = parse(text)
    if not rng and plats != ALL:
        td = day0(datetime.now(TZ))
        rng = (td - timedelta(days=29), td)
    if not rng:
        return
    send(["⏳ Rapor hazırlanıyor..."], chat)
    deliver(*rng, plats, chat)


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
    if os.environ.get("MODE") == "cmd":
        handle(os.environ.get("CMD_TEXT", ""), str(os.environ.get("CMD_CHAT", "")))
    elif os.environ.get("MODE") == "poll":
        poll()
    else:
        d = day0(datetime.now(TZ))
        deliver(d, d, chat=[TG_CHAT, *GROUPS])
