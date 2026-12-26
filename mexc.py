#!/usr/bin/env python3
"""HypeRadar jalur MEXC (paper trading).
1) Listing baru: koin yang sama "dibeli" 5 menit, 1 jam, dan 24 jam setelah listing, untuk membandingkan waktu masuk.
   Dihitung dari candle, jadi tetap benar walau scan terlambat.
2) Token lama: yang memenuhi syarat saat scan, dengan pembanding acak."""
import json, os, random, re, time, urllib.parse
from datetime import datetime
import hype as h

STATE = os.path.join(h.ROOT, "mexc.json")
MX = "https://api.mexc.com/api/v3"
JAM, M5 = h.JAM, 300_000
JEDA = {"baru 5m": M5, "baru 1j": JAM, "baru 24j": 24 * JAM}
BUKAN = re.compile(r"stock|tokenized|\betf\b|ondo|xstock|gold|silver", re.I)
RANTAI = ["ethereum", "solana", "binance-smart-chain", "base", "arbitrum-one", "polygon-pos", "optimistic-ethereum", "avalanche"]

def mx(path, **q):
    time.sleep(0.15)
    return h.fetch(f"{MX}/{path}" + (f"?{urllib.parse.urlencode(q)}" if q else ""))

def candle(sym, mulai, sampai, interval="5m", lebar=M5):
    """Candle MEXC dalam rentang waktu, diambil per 400 candle."""
    out, t = [], int(mulai)
    while t < sampai:
        akhir = min(int(sampai), t + 400 * lebar)
        k = mx("klines", symbol=sym + "USDT", interval=interval, startTime=t, endTime=akhir, limit=500)
        out += [[int(x[0]), *map(float, x[1:5]), float(x[7])] for x in k if t <= int(x[0]) < akhir]
        t = akhir
    return sorted(out)

def daftar():
    """symbol dasar -> info dari exchangeInfo (hanya pair USDT, bukan saham/komoditas/leverage)."""
    out = {}
    for s in mx("exchangeInfo")["symbols"]:
        base = s.get("baseAsset", "")
        if (s.get("quoteAsset") != "USDT" or base in h.STABIL or re.search(r"\d[LS]$", base)
                or BUKAN.search(s.get("fullName") or "")):
            continue
        out[base] = {"nama": s.get("fullName") or base, "buka": int(h.num(s.get("firstOpenTime"), 0)),
                     "kontrak": (s.get("contractAddress") or "").strip(), "online": str(s.get("status")) in ("1", "ENABLED")}
    return out

def harga_kini():
    out = {}
    for t in mx("ticker/24hr"):
        s = t["symbol"]
        if not s.endswith("USDT"):
            continue
        p, bid, ask = h.num(t.get("lastPrice"), 0), h.num(t.get("bidPrice"), 0), h.num(t.get("askPrice"), 0)
        if p > 0:
            out[s[:-4]] = {"harga": p, "volume": h.num(t.get("quoteVolume"), 0),
                           "ubah24": 100 * h.num(t.get("priceChangePercent"), 0),  # MEXC mengirim rasio
                           "spread": 100 * (ask - bid) / p if bid and ask else None, "ask": ask or p}
    return out

def peta_kontrak():
    """alamat kontrak -> (id CoinGecko, platform). Dicocokkan lewat alamat, bukan nama."""
    out = {}
    for c in h.fetch(f"{h.CG}/coins/list?include_platform=true"):
        for p, a in (c.get("platforms") or {}).items():
            if a and p in RANTAI:
                out.setdefault(a.lower(), (c["id"], p))
    return out

def cek_kontrak(alamat, peta):
    ketemu = peta.get(alamat.lower()) if alamat else None
    platform = ketemu[1] if ketemu else ("solana" if re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", alamat or "") else None)
    kontrak = None
    if platform:
        try:
            kontrak = h.cek_kontrak(h.CHAIN[platform][0], alamat)
        except Exception as e:
            print("  goplus gagal:", e)
    o = h.nilai_onchain(kontrak, None)
    return {"status": o["status"], "temuan": o["temuan"], "chain": platform}

# ---------- trade ----------
def posisi(sym, harga, waktu, c, biaya, **lain):
    p = h.posisi_baru(sym, harga, waktu, {**c, "take_profit_pct": c["take_profit_pct"], "stop_loss_pct": c["stop_loss_pct"]},
                      biaya_sisi_pct=round(biaya, 3), harga_kini=harga, mexc=True, **lain)
    p["cek_sampai"] = waktu // M5 * M5 if lain.get("strategi") in JEDA else (waktu // M5 + 1) * M5
    return p

def tutup(p, harga, waktu, sebab, c):
    return h.tutup(p, harga, waktu, sebab, {**c, "fee_pct_per_sisi": p["biaya_sisi_pct"]})

def hangus(p, now):
    rugi = p["ukuran"] * (1 + p["biaya_sisi_pct"] / 100)
    return {**p, "keluar": 0, "waktu_keluar": now, "sebab": "delisting", "pnl": round(-rugi, 4), "pnl_pct": round(-100 * rugi / p["ukuran"], 2)}

def cek_posisi(p, now, c, info):
    if not info or not info["online"]:
        return hangus(p, now)
    batas = p["waktu_masuk"] + c["maks_tahan_jam"] * JAM
    for t, o, hi, lo, cl, _ in candle(p["koin"], p["cek_sampai"], min(now, batas + 6 * JAM)):
        if t >= batas:
            return tutup(p, o, t, "waktu habis", c)
        if t + M5 > now:
            break
        if lo <= p["sl"]:
            return tutup(p, min(cl, p["sl"]), t, "SL", c)  # harga bisa melompati SL
        if hi >= p["tp"]:
            return tutup(p, p["tp"], t, "TP", c)
        p["cek_sampai"], p["harga_kini"] = t + M5, cl
    return tutup(p, p["harga_kini"], batas, "waktu habis", c) if now >= batas + 6 * JAM else None

# ---------- listing baru ----------
def waktu_listing(sym, st, now):
    """Dipakai bila MEXC tidak memberi firstOpenTime: candle pertama dalam 5 hari terakhir.
    None = belum ada candle; 0 = sudah diperdagangkan sebelum jendela itu (bukan listing baru)."""
    awal = int(max(st["mulai"], now - 5 * 24 * JAM)) // M5 * M5
    k = candle(sym, awal, now)
    if not k:
        return None
    return 0 if k[0][0] <= awal + M5 else k[0][0]

def listing_baru(st, now, c, info, pasar, peta, galat):
    kenal = {r["koin"] for r in st["listing"]}
    lama = set(st["simbol"])
    hari = lambda ms: str(datetime.fromtimestamp(ms / 1000, h.WITA).date())
    # hanya listing setelah sistem mulai berjalan (uji ke depan), diproses urut waktu listing
    calon = []
    for sym, s in info.items():
        if sym in kenal or not s["online"] or sym not in pasar or (sym in lama and s["buka"] < st["mulai"]):
            continue
        try:
            buka = s["buka"] if s["buka"] >= st["mulai"] else waktu_listing(sym, st, now)
        except Exception as e:
            galat.append(f"waktu listing {sym}: {e}")
            continue
        if buka == 0:
            st["simbol"].append(sym)
        elif buka and now >= buka + 2 * M5:
            calon.append((buka, sym, s))
    for buka, sym, s in sorted(calon):
        s = {**s, "buka": buka}
        try:
            k = candle(sym, s["buka"] // M5 * M5, s["buka"] // M5 * M5 + 2 * M5)
            if not k:
                continue
            o = cek_kontrak(s["kontrak"], peta)
            vol5 = k[0][5]
            tolak = []
            if vol5 < c["volume_5m_min_usd"]:
                tolak.append(f"volume 5 menit pertama di bawah ${c['volume_5m_min_usd']:,}")
            if o["status"] == "bahaya":
                tolak.append("on-chain berbahaya")
            dipilih = not tolak and sum(r["dipilih"] and hari(r["buka"]) == hari(s["buka"]) for r in st["listing"]) < c["maks_listing_per_hari"]
            st["listing"].append({"koin": sym, "nama": s["nama"], "buka": s["buka"], "waktu": s["buka"] + M5, "harga": k[0][4],
                                  "volume_5m": round(vol5), "kontrak": s["kontrak"], "onchain": o, "tolak": tolak,
                                  "lolos": not tolak, "dipilih": dipilih, "masuk": [], "hasil": {}})
        except Exception as e:
            galat.append(f"listing {sym}: {e}")

    # buka posisi virtual di tiap jeda waktu untuk listing terpilih
    for r in st["listing"]:
        if not r["dipilih"]:
            continue
        for nama, jeda in JEDA.items():
            t = (r["buka"] + jeda) // M5 * M5
            if jeda == M5:
                t = r["buka"] // M5 * M5 + M5
            if nama in r["masuk"] or now < t + M5:
                continue
            try:
                k = candle(r["koin"], t, t + M5)
                if not k:
                    continue
                p = posisi(r["koin"], k[0][1], t, c, c["fee_pct_per_sisi"] + c["slippage_listing_pct"], strategi=nama,
                           nama=r["nama"], kontrak=r["kontrak"], chain=r["onchain"]["chain"], onchain=r["onchain"]["status"],
                           alasan=[f"listing baru, volume 5 menit pertama ${r['volume_5m']:,}", f"masuk {nama[5:]} setelah listing"])
                st["posisi"].append(p)
                st["kas"] -= p["ukuran"] * (1 + p["biaya_sisi_pct"] / 100)
                r["masuk"].append(nama)
            except Exception as e:
                galat.append(f"masuk {r['koin']}: {e}")

    for r in st["listing"]:
        for nama, jam in h.HORIZON.items():
            target = r["waktu"] + jam * JAM
            if r["hasil"].get(nama) is None and now >= target + M5:
                try:
                    k = candle(r["koin"], target // M5 * M5, target // M5 * M5 + M5)
                    if k:
                        r["hasil"][nama] = round(100 * (k[0][1] / r["harga"] - 1), 2)
                    elif not info.get(r["koin"], {}).get("online"):
                        r["hasil"][nama] = -100.0
                except Exception as e:
                    print("  ukur gagal", r["koin"], e)

# ---------- token lama ----------
def token_lama(st, now, c, info, pasar, peta, galat):
    batas = now - c["umur_lama_min_hari"] * 24 * JAM
    muda = {r["koin"] for r in st["listing"] if r["buka"] >= batas}
    # umur juga dijamin oleh syarat 7 candle harian penuh di bawah
    lama = [s for s, i in info.items() if i["online"] and s in pasar and i["buka"] < batas and s not in muda]
    dasar = [s for s in lama if pasar[s]["volume"] >= c["volume_min_usd"]]
    calon = [s for s in dasar if c["naik_min"] <= pasar[s]["ubah24"] <= c["naik_maks"]
             and (pasar[s]["spread"] or 99) <= c["spread_maks_pct"]
             and info[s]["kontrak"].lower() in peta]
    calon.sort(key=lambda s: -pasar[s]["volume"])
    kuat = []
    for s in calon[:c["maks_diperiksa"]]:
        try:
            d = candle(s, now - 9 * 24 * JAM, now, "1d", 24 * JAM)
            d = [x for x in d if x[0] + 24 * JAM <= now][-7:]
            if len(d) < 7:
                continue
            rata = sum(x[5] for x in d) / 7
            rasio = pasar[s]["volume"] / rata if rata else 0
            if c["rasio_volume_min"] <= rasio <= c["rasio_volume_maks"]:
                kuat.append((s, round(rasio, 2), peta[info[s]["kontrak"].lower()][0]))
        except Exception as e:
            galat.append(f"volume {s}: {e}")
    data = {}
    if kuat:
        ids = urllib.parse.quote(",".join(x[2] for x in kuat))
        data = {d["id"]: d for d in h.fetch(f"{h.CG}/coins/markets?vs_currency=usd&ids={ids}&per_page=250")}
    hasil = []
    for s, rasio, cid in kuat:
        d = data.get(cid) or {}
        mc, beredar, total = d.get("market_cap"), d.get("circulating_supply"), d.get("total_supply")
        tolak = []
        if not mc or not c["mcap_min_usd"] <= mc <= c["mcap_maks_usd"]:
            tolak.append("market cap di luar rentang atau tidak diketahui")
        if not beredar or not total or beredar / total < c["beredar_min"]:
            tolak.append("supply beredar kurang dari 30% atau tidak diketahui")
        o = None
        if not tolak:
            o = cek_kontrak(info[s]["kontrak"], peta)
            if o["status"] in ("bahaya", "tidak bisa dicek"):
                tolak.append(f"on-chain {o['status']}")
        hasil.append({"koin": s, "nama": info[s]["nama"], "kontrak": info[s]["kontrak"], "harga": pasar[s]["harga"],
                      "naik_24j": round(pasar[s]["ubah24"], 2), "volume_24j": round(pasar[s]["volume"]), "rasio_volume": rasio,
                      "market_cap": mc, "beredar_pct": round(100 * beredar / total) if beredar and total else None,
                      "onchain": o, "tolak": tolak, "lolos": not tolak})
    st["hitung"] = {"pair": len(lama), "volume": len(dasar), "disaring": len(calon), "volume_naik": len(kuat)}
    st["kandidat"] = sorted(hasil, key=lambda k: (not k["lolos"], -k["rasio_volume"]))

    hari = lambda ms: datetime.fromtimestamp(ms / 1000, h.WITA).date()
    semua = [p for p in st["posisi"] + st["riwayat"] if p["strategi"] == "lama"]
    jatah = c["maks_trade_per_hari"] - sum(hari(p["waktu_masuk"]) == hari(now) for p in semua)
    baru_dibeli = {p["koin"] for p in semua if now - p["waktu_masuk"] < 7 * 24 * JAM}
    for k in st["kandidat"]:
        if jatah <= 0 or st["kas"] < c["ukuran_posisi"] * 1.03:
            break
        s = k["koin"]
        if not k["lolos"] or s in baru_dibeli:
            continue
        biaya = c["fee_pct_per_sisi"] + c["slippage_lama_pct"]
        p = posisi(s, pasar[s]["ask"], now, c, biaya, strategi="lama", nama=k["nama"], kontrak=k["kontrak"],
                   chain=k["onchain"]["chain"], onchain=k["onchain"]["status"],
                   alasan=[f"volume {k['rasio_volume']}x rata-rata 7 hari", f"harga 24 jam {k['naik_24j']:+}%",
                           f"market cap ${k['market_cap']:,.0f}", f"supply beredar {k['beredar_pct']}%"])
        st["posisi"].append(p)
        st["kas"] -= p["ukuran"] * (1 + p["biaya_sisi_pct"] / 100)
        jatah -= 1
        acak = [x for x in dasar if x != s]
        if acak:
            r = random.choice(acak)
            st["posisi_kontrol"].append(posisi(r, pasar[r]["ask"], now, c, biaya, strategi="lama acak"))

def main():
    with open(os.path.join(h.ROOT, "config.json"), encoding="utf-8") as f:
        c = json.load(f)["mexc"]
    now = int(time.time() * 1000)
    if os.path.exists(STATE) and os.environ.get("RESET") != "true":
        with open(STATE, encoding="utf-8") as f:
            st = json.load(f)
    else:
        st = {"kas": c["modal_awal"], "mulai": now, "posisi": [], "riwayat": [], "posisi_kontrol": [],
              "riwayat_kontrol": [], "listing": [], "kandidat": []}
    galat = []
    info, pasar = daftar(), harga_kini()
    try:
        peta = peta_kontrak()
    except Exception as e:
        peta = {}
        galat.append(f"daftar kontrak CoinGecko: {e}")
    if not st.get("simbol"):  # run pertama: semua pair yang sudah diperdagangkan dianggap lama
        st["simbol"] = sorted(set(info) & set(pasar))
    for nama, fungsi in (("listing baru", lambda: listing_baru(st, now, c, info, pasar, peta, galat)),
                         ("token lama", lambda: token_lama(st, now, c, info, pasar, peta, galat))):
        try:
            fungsi()
        except Exception as e:
            galat.append(f"{nama}: {e}")

    for terbuka, riw in (("posisi", "riwayat"), ("posisi_kontrol", "riwayat_kontrol")):
        sisa = []
        for p in st[terbuka]:
            try:
                hasil = cek_posisi(p, now, c, info.get(p["koin"]))
            except Exception as e:
                hasil, _ = None, galat.append(f"cek {p['koin']}: {e}")
            if hasil:
                st[riw].append(hasil)
                if terbuka == "posisi":
                    st["kas"] += p["ukuran"] * (1 + p["biaya_sisi_pct"] / 100) + hasil["pnl"]
            else:
                sisa.append(p)
        st[terbuka] = sisa

    st["listing"] = st["listing"][-600:]
    st["kas"] = round(st["kas"], 4)
    st["equity"] = round(st["kas"] + sum(p["ukuran"] / p["masuk"] * p["harga_kini"] for p in st["posisi"]), 2)
    st["ringkasan"] = {
        "trade": h.ringkas_trade(st["riwayat"]), "trade_kontrol": h.ringkas_trade(st["riwayat_kontrol"]),
        "strategi": {n: h.ringkas_trade([t for t in st["riwayat"] if t["strategi"] == n]) for n in [*JEDA, "lama"]},
        "lolos": h.ringkas([r for r in st["listing"] if r["lolos"]]),
        "ditolak": h.ringkas([r for r in st["listing"] if not r["lolos"]])}
    st["config"], st["scan_terakhir"], st["galat"] = c, now, galat[-10:]
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, separators=(",", ":"))
    print(f"MEXC: pair {len(info)}, listing baru {len(st['listing'])}, kandidat lama {len(st['kandidat'])}, "
          f"posisi {len(st['posisi'])}, equity {st['equity']}, galat {len(galat)}")
    print("  saringan token lama:", st.get("hitung"))
    for g in galat:
        print("  !", g)

if __name__ == "__main__":
    main()
