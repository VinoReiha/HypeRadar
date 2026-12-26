#!/usr/bin/env python3
"""HypeRadar: pantau koin trending, teliti, paper trade, dan ukur hasilnya. Tanpa library tambahan."""
import json, os, random, statistics, time, html
import urllib.parse, urllib.request, urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(ROOT, "state.json")
CG = "https://api.coingecko.com/api/v3"
BN = "https://data-api.binance.vision/api/v3"
GT = "https://api.geckoterminal.com/api/v2"
GP = "https://api.gopluslabs.io/api/v1"
WITA = timezone(timedelta(hours=8))
JAM = 3600_000
HORIZON = {"1j": 1, "24j": 24, "7h": 168}
# platform CoinGecko -> (chain id GoPlus, network GeckoTerminal)
CHAIN = {
    "ethereum": ("1", "eth"), "solana": ("solana", "solana"),
    "binance-smart-chain": ("56", "bsc"), "base": ("8453", "base"),
    "arbitrum-one": ("42161", "arbitrum"), "polygon-pos": ("137", "polygon_pos"),
    "optimistic-ethereum": ("10", "optimism"), "avalanche": ("43114", "avax"),
}
STABIL = {"USDC", "FDUSD", "TUSD", "DAI", "USDP", "EUR", "EURI", "AEUR", "USD1", "USDE", "XUSD", "BFUSD", "RLUSD", "PAXG", "WBTC", "WBETH", "BNSOL", "U"}
KATEGORI = {
    "listing": ["listing", "lists ", "will list", "listed on"],
    "unlock": ["unlock"],
    "kemitraan": ["partnership", "partners with", "teams up", "integrat", "collaborat"],
    "upgrade": ["mainnet", "upgrade", "launch", "hard fork", "roadmap"],
    "airdrop": ["airdrop"],
    "peretasan": ["hack", "exploit", "drained", "stolen", "rug pull", "scam"],
    "hukum/delisting": ["delist", "lawsuit", "sec charges", "investigat", "indict"],
}
POSITIF = {"listing", "kemitraan", "upgrade"}
NEGATIF = {"peretasan", "hukum/delisting"}

def num(x, d=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d

def fetch(url, teks=False, coba=3):
    head = {"User-Agent": "Mozilla/5.0 HypeRadar", "Accept": "*/*"}
    if url.startswith(CG):
        time.sleep(2.5)
        if os.environ.get("COINGECKO_API_KEY"):
            head["x-cg-demo-api-key"] = os.environ["COINGECKO_API_KEY"]
    elif url.startswith((GT, GP)):
        time.sleep(2.0)
    for i in range(coba):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=head), timeout=30) as r:
                body = r.read().decode("utf-8", "replace")
            return body if teks else json.loads(body)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503) or i == coba - 1:
                raise
            time.sleep(20 * (i + 1))
        except Exception:
            if i == coba - 1:
                raise
            time.sleep(5)

# ---------- Binance ----------
def pasar_binance(now):
    """symbol dasar -> {harga, volume} untuk pair USDT yang aktif."""
    out = {}
    for t in fetch(f"{BN}/ticker/24hr"):
        s = t["symbol"]
        if not s.endswith("USDT") or now - int(t["closeTime"]) > 2 * JAM:
            continue
        base, harga = s[:-4], num(t["lastPrice"], 0)
        if harga > 0 and base not in STABIL:
            out[base] = {"harga": harga, "volume": num(t["quoteVolume"], 0), "ubah24": num(t["priceChangePercent"], 0)}
    return out

def klines(sym, interval, start=None, limit=1000):
    q = {"symbol": sym + "USDT", "interval": interval, "limit": limit}
    if start is not None:
        q["startTime"] = int(start)
    return fetch(f"{BN}/klines?{urllib.parse.urlencode(q)}")

def perilaku_binance(sym):
    """Volume 24 jam terakhir dibanding rata-rata harian 7 hari sebelumnya, dan porsi taker beli."""
    k = klines(sym, "1h", limit=193)[:-1]  # buang candle yang belum selesai
    if len(k) < 192:
        return {"rasio_volume": None, "porsi_beli": None}
    akhir, lalu = k[-24:], k[-192:-24]
    v24 = sum(float(c[7]) for c in akhir)
    rata = sum(float(c[7]) for c in lalu) / 7
    return {"rasio_volume": round(v24 / rata, 2) if rata else None,
            "porsi_beli": round(100 * sum(float(c[10]) for c in akhir) / v24, 1) if v24 else None}

# ---------- Profil ----------
def profil_cg(cid):
    d = fetch(f"{CG}/coins/{urllib.parse.quote(cid)}?localization=false&tickers=false&community_data=false&developer_data=true")
    m, l, dev = d.get("market_data") or {}, d.get("links") or {}, d.get("developer_data") or {}
    platforms = {k: v for k, v in (d.get("platforms") or {}).items() if k and v}
    utama = d.get("asset_platform_id")
    urut = ([utama] if utama else []) + list(CHAIN)
    pilih = next((p for p in urut if p in CHAIN and p in platforms), None) if utama else None
    github = [u for u in (l.get("repos_url") or {}).get("github", []) if u]
    return {
        "market_cap": (m.get("market_cap") or {}).get("usd"),
        "rank": d.get("market_cap_rank"),
        "supply_beredar": m.get("circulating_supply"),
        "supply_total": m.get("total_supply"),
        "supply_maks": m.get("max_supply"),
        "naik_7h": m.get("price_change_percentage_7d"),
        "website": next((u for u in l.get("homepage") or [] if u), None),
        "github": github[0] if github else None,
        "commit_4mgg": dev.get("commit_count_4_weeks"),
        "twitter": l.get("twitter_screen_name"),
        "whitepaper": l.get("whitepaper"),
        "kategori": [c for c in (d.get("categories") or []) if c][:4],
        "chain": pilih, "kontrak": platforms.get(pilih) if pilih else None,
    }

# ---------- On-chain ----------
def cek_kontrak(chain_id, alamat):
    a = urllib.parse.quote(alamat)
    url = f"{GP}/solana/token_security?contract_addresses={a}" if chain_id == "solana" else f"{GP}/token_security/{chain_id}?contract_addresses={a}"
    res = fetch(url).get("result") or {}
    d = next((v for k, v in res.items() if k.lower() == alamat.lower()), None)
    if not d:
        return None
    holders = d.get("holders") or []
    biasa = [h for h in holders if not h.get("tag") and str(h.get("is_contract", 0)) != "1" and str(h.get("is_locked", 0)) != "1"]
    top10 = round(100 * sum(num(h.get("percent"), 0) for h in biasa[:10]), 1) if holders else None
    flag = lambda k: (d.get(k) or {}).get("status") == "1" if isinstance(d.get(k), dict) else str(d.get(k)) == "1"
    return {"jumlah_holder": int(num(d.get("holder_count"), 0)) or None, "top10": top10,
            "honeypot": flag("is_honeypot"), "bisa_cetak": flag("is_mintable") or flag("mintable"),
            "bisa_bekukan": flag("freezable") or flag("transfer_pausable"),
            "pajak_jual": round(100 * num(d.get("sell_tax"), 0), 1)}

def cek_dex(network, alamat):
    pools = fetch(f"{GT}/networks/{network}/tokens/{urllib.parse.quote(alamat)}/pools").get("data") or []
    if not pools:
        return None
    tot = {"buys": 0, "sells": 0, "buyers": 0, "sellers": 0}
    vol = likuid = 0.0
    for p in pools[:20]:
        a = p.get("attributes") or {}
        t = (a.get("transactions") or {}).get("h24") or {}
        for k in tot:
            tot[k] += int(num(t.get(k), 0))
        vol += num((a.get("volume_usd") or {}).get("h24"), 0)
        likuid += num(a.get("reserve_in_usd"), 0)
    return {**tot, "volume": round(vol), "likuiditas": round(likuid)}

def nilai_onchain(kontrak, dex):
    """Aturan sederhana. 'bersih' berarti tidak ada anomali yang tertangkap, bukan jaminan sehat."""
    if not kontrak and not dex:
        return {"status": "tidak bisa dicek", "temuan": ["Koin native atau data on-chain tidak tersedia"]}
    bahaya, waspada = [], []
    if kontrak:
        if kontrak["honeypot"]:
            bahaya.append("Kontrak terindikasi honeypot (tidak bisa dijual)")
        if kontrak["pajak_jual"] > 10:
            bahaya.append(f"Pajak jual {kontrak['pajak_jual']}%")
        if (kontrak["top10"] or 0) > 50:
            waspada.append(f"10 dompet biasa teratas memegang {kontrak['top10']}% supply")
        if kontrak["bisa_cetak"]:
            waspada.append("Supply masih bisa dicetak")
        if kontrak["bisa_bekukan"]:
            waspada.append("Transfer bisa dibekukan atau dijeda")
    if dex:
        dompet, trx = dex["buyers"] + dex["sellers"], dex["buys"] + dex["sells"]
        if dompet >= 20 and trx / dompet > 8:
            waspada.append(f"{trx / dompet:.0f} transaksi per dompet (indikasi bot atau wash trading)")
        if dex["likuiditas"] > 0 and dex["volume"] / dex["likuiditas"] > 10:
            waspada.append(f"Volume DEX {dex['volume'] / dex['likuiditas']:.0f}x likuiditas (tidak wajar)")
        if dex["buyers"] >= 20 and dex["sellers"] > 2 * dex["buyers"]:
            waspada.append("Dompet penjual lebih dari 2x dompet pembeli")
    status = "bahaya" if bahaya else "waspada" if waspada else "bersih"
    return {"status": status, "temuan": bahaya + waspada or ["Tidak ada anomali yang tertangkap"]}

def onchain(prof):
    if not prof.get("chain"):
        return {**nilai_onchain(None, None), "chain": None}
    cid, net = CHAIN[prof["chain"]]
    kontrak = dex = None
    try:
        kontrak = cek_kontrak(cid, prof["kontrak"])
    except Exception as e:
        print("  goplus gagal:", e)
    try:
        dex = cek_dex(net, prof["kontrak"])
    except Exception as e:
        print("  geckoterminal gagal:", e)
    return {**nilai_onchain(kontrak, dex), "chain": prof["chain"], "kontrak": kontrak, "dex": dex}

# ---------- Berita ----------
def berita(nama, sym, now):
    q = urllib.parse.quote(f'"{nama}" {sym} crypto when:3d')
    xml = fetch(f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en", teks=True)
    hasil = []
    for it in ET.fromstring(xml).iter("item"):
        judul = html.unescape(it.findtext("title") or "")
        rendah = judul.lower()
        if nama.lower() not in rendah and sym.lower() not in rendah.split():
            continue
        try:
            waktu = int(parsedate_to_datetime(it.findtext("pubDate")).timestamp() * 1000)
        except Exception:
            continue
        if now - waktu > 72 * JAM:
            continue
        hasil.append({"judul": judul[:160], "link": it.findtext("link"), "waktu": waktu,
                      "tag": [k for k, kata in KATEGORI.items() if any(x in rendah for x in kata)]})
    hasil.sort(key=lambda x: -x["waktu"])
    return hasil[:8]

# ---------- Skor & tanda bahaya ----------
def tanda_bahaya(k, cfg):
    f, p = [], k["profil"]
    if k["volume_usd"] < cfg["volume_min_usd"]:
        f.append("Likuiditas tipis di Binance")
    if p.get("market_cap") and p["market_cap"] < 50e6:
        f.append("Market cap di bawah $50 juta")
    if p.get("supply_beredar") and p.get("supply_total") and p["supply_beredar"] / p["supply_total"] < 0.3:
        f.append("Kurang dari 30% supply beredar (risiko unlock)")
    if not p.get("github"):
        f.append("Tidak ada repositori kode publik di CoinGecko")
    if not p.get("website"):
        f.append("Tidak ada website resmi di CoinGecko")
    for t in sorted({t for b in k["berita"] for t in b["tag"]} & NEGATIF):
        f.append(f"Berita negatif: {t}")
    return f

def hitung_skor(k, cfg):
    """Aturan dikunci sebelum data terkumpul. Mengembalikan (skor, alasan, penolakan)."""
    s, alasan, tolak = 0, [], []
    def tambah(n, teks):
        nonlocal s
        s += n
        alasan.append(f"+{n} {teks}")
    u = k["naik_24j"]
    if -5 <= u <= 10:
        tambah(25, f"harga belum naik jauh ({u:+.1f}% dalam 24 jam)")
    elif 10 < u <= 25:
        tambah(10, f"harga mulai naik ({u:+.1f}% dalam 24 jam)")
    r = k["rasio_volume"]
    if r is not None and 1.2 <= r <= 3:
        tambah(25, f"volume mulai naik ({r}x rata-rata 7 hari)")
    elif r is not None and r < 1.2:
        tambah(10, f"volume belum spike ({r}x)")
    if (k["porsi_beli"] or 0) > 50:
        tambah(10, f"pembeli agresif lebih banyak ({k['porsi_beli']}%)")
    if k["volume_usd"] >= 10e6:
        tambah(10, "likuid (volume ≥ $10 juta)")
    p = k["profil"]
    if p.get("supply_beredar") and p.get("supply_total") and p["supply_beredar"] / p["supply_total"] >= 0.5:
        tambah(10, "mayoritas supply sudah beredar")
    tag = {t for b in k["berita"] for t in b["tag"]}
    if tag & POSITIF:
        tambah(10, "ada katalis berita: " + ", ".join(sorted(tag & POSITIF)))
    if k["peringkat_trending"] <= 7:
        tambah(10, f"peringkat trending #{k['peringkat_trending']}")
    if u > 25:
        tolak.append("harga sudah naik lebih dari 25%")
    if k["volume_usd"] < cfg["volume_min_usd"]:
        tolak.append("likuiditas tipis")
    if k["onchain"]["status"] == "bahaya":
        tolak.append("on-chain berbahaya")
    if tag & NEGATIF:
        tolak.append("ada berita negatif")
    return s, alasan, tolak

# ---------- Paper trading ----------
def posisi_baru(sym, harga, now, cfg, **lain):
    return {"koin": sym, "masuk": harga, "waktu_masuk": now, "cek_sampai": (now // 60000 + 1) * 60000,
            "tp": harga * (1 + cfg["take_profit_pct"] / 100), "sl": harga * (1 - cfg["stop_loss_pct"] / 100),
            "ukuran": cfg["ukuran_posisi"], **lain}

def tutup(pos, harga, waktu, sebab, cfg):
    fee, u = cfg["fee_pct_per_sisi"] / 100, pos["ukuran"]
    kembali = u / pos["masuk"] * harga * (1 - fee)
    pnl = kembali - u * (1 + fee)
    return {**pos, "keluar": harga, "waktu_keluar": waktu, "sebab": sebab,
            "pnl": round(pnl, 4), "pnl_pct": round(100 * pnl / u, 2)}

def cek_posisi(pos, now, cfg, ambil=klines):
    """Telusuri candle 1m sejak cek terakhir. SL didahulukan bila satu candle kena dua-duanya."""
    batas = pos["waktu_masuk"] + cfg["maks_tahan_jam"] * JAM
    while pos["cek_sampai"] < now - 60000:
        k = ambil(pos["koin"], "1m", pos["cek_sampai"], 1000)
        if not k:
            break
        for c in k:
            buka, tinggi, rendah, tutupan, waktu = float(c[1]), float(c[2]), float(c[3]), float(c[4]), int(c[0])
            if waktu >= batas:
                return tutup(pos, buka, waktu, "waktu habis", cfg)
            if waktu + 60000 > now:
                return None
            if rendah <= pos["sl"]:
                return tutup(pos, min(buka, pos["sl"]), waktu, "SL", cfg)
            if tinggi >= pos["tp"]:
                return tutup(pos, pos["tp"], waktu, "TP", cfg)
            pos["cek_sampai"], pos["terakhir"] = waktu + 60000, tutupan
    return None

# ---------- Pengukuran ----------
def ukur(rec, now, ambil=klines):
    for nama, jam in HORIZON.items():
        target = rec["waktu"] + jam * JAM
        if rec["hasil"].get(nama) is None and now >= target + 60000:
            try:
                k = ambil(rec["koin"], "1m", target, 1)
                if k and int(k[0][0]) - target < 6 * JAM:
                    rec["hasil"][nama] = round(100 * (float(k[0][1]) / rec["harga"] - 1), 2)
            except Exception as e:
                print("  ukur gagal", rec["koin"], e)

def ringkas(recs):
    out = {}
    for n in HORIZON:
        v = [r["hasil"][n] for r in recs if r["hasil"].get(n) is not None]
        out[n] = {"n": len(v), "rata": round(statistics.mean(v), 2) if v else None,
                  "median": round(statistics.median(v), 2) if v else None,
                  "naik": round(100 * sum(x > 0 for x in v) / len(v)) if v else None}
    return out

def ringkas_trade(t):
    return {"n": len(t), "menang": sum(x["pnl"] > 0 for x in t), "total": round(sum(x["pnl"] for x in t), 2),
            "rata": round(sum(x["pnl"] for x in t) / len(t), 3) if t else None}

# ---------- Utama ----------
def muat(cfg):
    if os.path.exists(STATE) and os.environ.get("RESET") != "true":
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    return {"kas": cfg["modal_awal"], "mulai": int(time.time() * 1000), "koin": {}, "posisi": [], "riwayat": [],
            "posisi_kontrol": [], "riwayat_kontrol": [], "deteksi": [], "kontrol": []}

def main():
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    st = muat(cfg)
    now = int(time.time() * 1000)
    galat = []
    pasar = pasar_binance(now)

    # 1) tutup posisi yang sudah kena TP / SL / batas waktu
    for buka, riw in (("posisi", "riwayat"), ("posisi_kontrol", "riwayat_kontrol")):
        sisa = []
        for p in st[buka]:
            try:
                hasil = cek_posisi(p, now, cfg)
            except Exception as e:
                hasil, _ = None, galat.append(f"cek {p['koin']}: {e}")
            if hasil:
                st[riw].append(hasil)
                if buka == "posisi":
                    st["kas"] += p["ukuran"] * (1 + cfg["fee_pct_per_sisi"] / 100) + hasil["pnl"]
            else:
                sisa.append(p)
        st[buka] = sisa

    # 2) ambil koin trending
    trending = [c["item"] for c in fetch(f"{CG}/search/trending").get("coins", [])]
    terdaftar, lain = [], []
    for i, c in enumerate(trending, 1):
        sym = c["symbol"].upper()
        (terdaftar if sym in pasar else lain).append((i, sym, c))
    nama_trending = {s for _, s, _ in terdaftar + lain}

    def acak():
        calon = [s for s, v in pasar.items() if v["volume"] >= cfg["volume_min_usd"] and s not in nama_trending]
        return random.choice(calon) if calon else None

    sekarang = []
    for i, sym, c in terdaftar:
        cid = c["id"]
        k = st["koin"].get(cid)
        baru = not k or now - k["terakhir_terlihat"] > cfg["episode_baru_setelah_jam"] * JAM
        try:
            prof = profil_cg(cid)
            # cocokkan harga supaya ticker kembar tidak tertukar
            harga_cg = num(((c.get("data") or {}).get("price")))
            if harga_cg and not 0.8 < pasar[sym]["harga"] / harga_cg < 1.25:
                print(f"  {sym}: harga tidak cocok dengan CoinGecko, dilewati")
                continue
            if baru:
                k = {"koin": sym, "nama": c["name"], "pertama": now, "harga_pertama": pasar[sym]["harga"],
                     "volume_pertama": pasar[sym]["volume"], "naik_24j_pertama": pasar[sym]["ubah24"]}
            k.update({"profil": prof, "harga": pasar[sym]["harga"], "volume_usd": pasar[sym]["volume"],
                      "naik_24j": pasar[sym]["ubah24"], "peringkat_trending": i, "terakhir_terlihat": now})
            k.update(perilaku_binance(sym))
            k["onchain"] = onchain(prof)
            try:
                k["berita"] = berita(c["name"], sym, now)
            except Exception as e:
                k["berita"] = k.get("berita", [])
                galat.append(f"berita {sym}: {e}")
            k["bahaya"] = tanda_bahaya(k, cfg)
            k["skor"], k["alasan"], k["tolak"] = hitung_skor(k, cfg)
            st["koin"][cid] = k
            sekarang.append(cid)
        except Exception as e:
            galat.append(f"profil {sym}: {e}")
            continue
        if baru:
            st["deteksi"].append({"koin": sym, "waktu": now, "harga": k["harga"], "skor": k["skor"], "hasil": {}})
            r = acak()
            if r:
                st["kontrol"].append({"koin": r, "waktu": now, "harga": pasar[r]["harga"], "hasil": {}})

    # 3) buka posisi pada kandidat terbaik
    hari = lambda ms: datetime.fromtimestamp(ms / 1000, WITA).date()
    semua = st["posisi"] + st["riwayat"]
    jatah = cfg["maks_trade_per_hari"] - sum(hari(p["waktu_masuk"]) == hari(now) for p in semua)
    biaya = cfg["ukuran_posisi"] * (1 + cfg["fee_pct_per_sisi"] / 100)
    calon = sorted((st["koin"][c] for c in sekarang), key=lambda k: (-k["skor"], k["peringkat_trending"]))
    for k in calon:
        sym = k["koin"]
        if jatah <= 0 or st["kas"] < biaya:
            break
        if k["skor"] < cfg["skor_minimal"] or k["tolak"] or any(p["koin"] == sym for p in st["posisi"]):
            continue
        # satu episode trending hanya boleh sekali dibeli
        if any(p["koin"] == sym and p["waktu_masuk"] >= k["pertama"] for p in semua):
            continue
        st["posisi"].append(posisi_baru(sym, k["harga"], now, cfg, skor=k["skor"], alasan=k["alasan"],
                                        onchain=k["onchain"]["status"], bahaya=k["bahaya"],
                                        berita=k["berita"][:3], rasio_volume=k["rasio_volume"],
                                        naik_24j=k["naik_24j"],
                                        chain=k["profil"]["chain"], kontrak=k["profil"]["kontrak"]))
        st["kas"] -= biaya
        jatah -= 1
        r = acak()
        if r:
            st["posisi_kontrol"].append(posisi_baru(r, pasar[r]["harga"], now, cfg))

    # 4) ukur hasil 1 jam / 24 jam / 7 hari
    for rec in st["deteksi"] + st["kontrol"]:
        ukur(rec, now)

    st["deteksi"], st["kontrol"] = st["deteksi"][-2000:], st["kontrol"][-2000:]
    st["koin"] = {c: k for c, k in st["koin"].items() if now - k["terakhir_terlihat"] < 7 * 24 * JAM}
    st["trending_sekarang"] = sekarang
    st["tidak_di_binance"] = [s for _, s, _ in lain]
    for p in st["posisi"]:
        p["harga_kini"] = pasar.get(p["koin"], {}).get("harga", p["masuk"])
    st["kas"] = round(st["kas"], 4)
    st["equity"] = round(st["kas"] + sum(p["ukuran"] / p["masuk"] * p["harga_kini"] for p in st["posisi"]), 2)
    st["ringkasan"] = {"trade": ringkas_trade(st["riwayat"]), "trade_kontrol": ringkas_trade(st["riwayat_kontrol"]),
                       "deteksi": ringkas(st["deteksi"]), "kontrol": ringkas(st["kontrol"])}
    st["config"], st["scan_terakhir"], st["galat"] = cfg, now, galat[-10:]
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, separators=(",", ":"))
    print(f"trending di Binance: {len(sekarang)}, posisi terbuka: {len(st['posisi'])}, equity: {st['equity']}, galat: {len(galat)}")
    for g in galat:
        print("  !", g)

if __name__ == "__main__":
    main()
