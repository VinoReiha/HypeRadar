#!/usr/bin/env python3
"""HypeRadar jalur DEX: saring pool trending GeckoTerminal, paper trade dengan biaya DEX, ukur hasilnya."""
import json, os, random, time, urllib.error
from datetime import datetime
import hype as h

STATE = os.path.join(h.ROOT, "dex.json")
JAM = h.JAM
NETWORK = {net: cid for cid, net in h.CHAIN.values()}
BUKAN_TARGET = h.STABIL | {"WETH", "WBNB", "SOL", "WSOL", "ETH", "BNB", "CBBTC", "BTCB", "WPOL", "WAVAX", "STETH", "WSTETH"}

def gt(path):
    time.sleep(5)  # batas tanpa API key kira-kira 10 panggilan per menit
    return h.fetch(h.GT + path)

def waktu_ms(teks):
    return int(datetime.fromisoformat(teks.replace("Z", "+00:00")).timestamp() * 1000)

def urai(p, now):
    a = p["attributes"]
    token = p["relationships"]["base_token"]["data"]["id"]
    net, kontrak = token.rsplit("_", 1)
    t = a.get("transactions") or {}
    v = a.get("volume_usd") or {}
    d = t.get("h24") or {}
    return {"nama": a.get("name", "?"), "simbol": a.get("name", "?").split(" / ")[0].upper(), "jaringan": net,
            "kontrak": kontrak, "pool": a["address"], "harga": h.num(a.get("base_token_price_usd"), 0),
            "likuiditas": h.num(a.get("reserve_in_usd"), 0), "fdv": h.num(a.get("fdv_usd")),
            "volume_24j": h.num(v.get("h24"), 0), "volume_1j": h.num(v.get("h1"), 0),
            "naik_24j": h.num((a.get("price_change_percentage") or {}).get("h24"), 0),
            "pembeli": int(h.num(d.get("buyers"), 0)), "penjual": int(h.num(d.get("sellers"), 0)),
            "transaksi": int(h.num(d.get("buys"), 0) + h.num(d.get("sells"), 0)),
            "umur_jam": round((now - waktu_ms(a["pool_created_at"])) / JAM, 1) if a.get("pool_created_at") else 0}

def saring(k, c):
    """Syarat yang bisa dicek dari data pool saja."""
    t = []
    if k["umur_jam"] < c["umur_min_jam"]: t.append("umur pool di bawah 24 jam")
    if k["umur_jam"] > c["umur_maks_hari"] * 24: t.append("umur pool di atas 30 hari")
    if k["likuiditas"] < c["likuiditas_min_usd"]: t.append("likuiditas tipis")
    if k["volume_24j"] < c["volume_min_usd"]: t.append("volume kecil")
    if k["pembeli"] < c["pembeli_unik_min"]: t.append("pembeli unik sedikit")
    if k["likuiditas"] and k["volume_24j"] / k["likuiditas"] > 10: t.append("volume tidak wajar dibanding likuiditas")
    if k["pembeli"] + k["penjual"] and k["transaksi"] / (k["pembeli"] + k["penjual"]) > 8:
        t.append("terlalu banyak transaksi per dompet (indikasi bot)")
    if not -20 <= k["naik_24j"] <= 100: t.append("harga 24 jam di luar -20% s/d +100%")
    return t

def cek_token(k, c):
    try:
        kontrak = h.cek_kontrak(NETWORK[k["jaringan"]], k["kontrak"])
    except Exception as e:
        print("  goplus gagal:", e)
        kontrak = None
    if not kontrak or kontrak["top10"] is None:
        return {"status": "tidak bisa dicek", "temuan": ["Data GoPlus tidak tersedia"]}, None, ["on-chain tidak bisa dicek"]
    o = h.nilai_onchain(kontrak, None)
    t = [] if o["status"] == "bersih" else [f"on-chain {o['status']}"]
    if kontrak["top10"] > c["top10_maks_pct"]: t.append(f"top 10 dompet {kontrak['top10']}%")
    return o, kontrak, t

def hitung_skor(k, kontrak):
    s, alasan = 0, []
    for syarat, n, teks in (
        (k["volume_1j"] * 24 > 1.2 * k["volume_24j"], 25, "volume 1 jam terakhir meningkat"),
        (k["pembeli"] > k["penjual"], 25, "pembeli lebih banyak dari penjual"),
        (-10 <= k["naik_24j"] <= 30, 25, f"harga belum naik jauh ({k['naik_24j']:+.1f}%)"),
        (k["likuiditas"] >= 500000, 15, "likuiditas ≥ $500 ribu"),
        (bool(kontrak) and kontrak["top10"] <= 15, 10, "supply tersebar (top 10 ≤ 15%)")):
        if syarat:
            s += n
            alasan.append(f"+{n} {teks}")
    return s, alasan

# ---------- trade ----------
def biaya_sisi(c, likuiditas, pajak=0):
    return c["fee_pct_per_sisi"] + c["slippage_dasar_pct"] + 200 * c["ukuran_posisi"] / max(likuiditas, 1) + pajak

def buka(k, now, c, pajak=0, **lain):
    b = round(biaya_sisi(c, k["likuiditas"], pajak), 3)
    cfg = {**c, "fee_pct_per_sisi": b}
    return h.posisi_baru(k["simbol"], k["harga"], now, cfg, nama=k["nama"], jaringan=k["jaringan"], pool=k["pool"],
                         kontrak=k["kontrak"], likuiditas=k["likuiditas"], biaya_sisi_pct=b, harga_kini=k["harga"], **lain)

def tutup(pos, harga, waktu, sebab, c):
    return h.tutup(pos, harga, waktu, sebab, {**c, "fee_pct_per_sisi": pos["biaya_sisi_pct"]})

def rugi_total(pos, now):
    u = pos["ukuran"]
    rugi = u * (1 + pos["biaya_sisi_pct"] / 100)
    return {**pos, "keluar": 0, "waktu_keluar": now, "sebab": "rug", "pnl": round(-rugi, 4), "pnl_pct": round(-100 * rugi / u, 2)}

def candle(net, pool, sebelum_ms, limit):
    """Candle 5 menit, urut dari yang lama. Waktu dalam milidetik."""
    d = gt(f"/networks/{net}/pools/{pool}/ohlcv/minute?aggregate=5&limit={limit}&currency=usd&token=base&before_timestamp={sebelum_ms // 1000}")
    return sorted([[int(x[0]) * 1000, *map(float, x[1:5])] for x in d["data"]["attributes"]["ohlcv_list"]])

def cek_posisi(pos, now, c):
    batas = pos["waktu_masuk"] + c["maks_tahan_jam"] * JAM
    try:
        a = gt(f"/networks/{pos['jaringan']}/pools/{pos['pool']}")["data"]["attributes"]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return rugi_total(pos, now)
        raise
    likuid, kini = h.num(a.get("reserve_in_usd")), h.num(a.get("base_token_price_usd"))
    k = candle(pos["jaringan"], pos["pool"], now, 1000)
    for waktu, o, hi, lo, cl in k:
        if waktu < pos["waktu_masuk"] or waktu >= batas:
            continue
        if lo <= pos["sl"]:
            # di DEX harga bisa melompat melewati SL: pakai harga terburuk antara SL dan penutupan candle
            sisa = likuid is not None and likuid <= c["rug_sisa_likuiditas"] * pos["likuiditas"]
            return rugi_total(pos, waktu) if sisa else tutup(pos, min(cl, pos["sl"]), waktu, "SL", c)
        if hi >= pos["tp"]:
            return tutup(pos, pos["tp"], waktu, "TP", c)
    if likuid is not None and likuid <= c["rug_sisa_likuiditas"] * pos["likuiditas"]:
        return rugi_total(pos, now)
    if kini:
        pos["harga_kini"] = kini
    if now >= batas:
        lewat = [x for x in k if x[0] >= batas]
        return tutup(pos, lewat[0][1] if lewat else pos["harga_kini"], batas, "waktu habis", c)
    return None

def ukur(st, now, maks=30):
    sisa = maks
    for rec in st["deteksi"]:
        for nama, jam in h.HORIZON.items():
            target = rec["waktu"] + jam * JAM
            if sisa <= 0 or rec["hasil"].get(nama) is not None or now < target + 300000:
                continue
            sisa -= 1
            try:
                k = candle(rec["jaringan"], rec["pool"], target, 12)
                if k:
                    rec["hasil"][nama] = round(100 * (k[-1][4] / rec["harga"] - 1), 2)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    rec["hasil"][nama] = -100.0
            except Exception as e:
                print("  ukur gagal", rec["nama"], e)

def main():
    with open(os.path.join(h.ROOT, "config.json"), encoding="utf-8") as f:
        c = json.load(f)["dex"]
    if os.path.exists(STATE) and os.environ.get("RESET") != "true":
        with open(STATE, encoding="utf-8") as f:
            st = json.load(f)
    else:
        st = {"kas": c["modal_awal"], "mulai": int(time.time() * 1000), "posisi": [], "riwayat": [],
              "posisi_kontrol": [], "riwayat_kontrol": [], "deteksi": [], "kandidat": []}
    now = int(time.time() * 1000)
    galat = []

    for terbuka, riw in (("posisi", "riwayat"), ("posisi_kontrol", "riwayat_kontrol")):
        sisa = []
        for p in st[terbuka]:
            try:
                hasil = cek_posisi(p, now, c)
            except Exception as e:
                hasil, _ = None, galat.append(f"cek {p['nama']}: {e}")
            if hasil:
                st[riw].append(hasil)
                if terbuka == "posisi":
                    st["kas"] += p["ukuran"] * (1 + p["biaya_sisi_pct"] / 100) + hasil["pnl"]
            else:
                sisa.append(p)
        st[terbuka] = sisa

    pools, kandidat, sudah = [], [], set()
    for hal in (1, 2):
        try:
            pools += gt(f"/networks/trending_pools?include=base_token&page={hal}")["data"]
        except Exception as e:
            galat.append(f"trending halaman {hal}: {e}")
    for p in pools:
        try:
            k = urai(p, now)
        except Exception as e:
            galat.append(f"urai pool: {e}")
            continue
        kunci = (k["jaringan"], k["kontrak"])
        if k["jaringan"] in NETWORK and k["simbol"] not in BUKAN_TARGET and k["harga"] > 0 and kunci not in sudah:
            sudah.add(kunci)
            kandidat.append(k)

    for k in kandidat:
        k["tolak"], k["onchain"], kontrak = saring(k, c), None, None
        if not k["tolak"]:  # GoPlus hanya untuk yang lolos syarat pool
            k["onchain"], kontrak, t = cek_token(k, c)
            k["tolak"] = t
        k["lolos"] = not k["tolak"]
        k["skor"], k["alasan"] = hitung_skor(k, kontrak)
        k["pajak"] = kontrak["pajak_jual"] if kontrak else 0

    # catat tiap token sekali per 7 hari, untuk membandingkan yang lolos dengan yang ditolak
    dikenal = {(r["jaringan"], r["kontrak"]) for r in st["deteksi"] if now - r["waktu"] < 7 * 24 * JAM}
    for k in kandidat:
        cukup_data = k["umur_jam"] >= c["umur_min_jam"] and k["likuiditas"] >= c["likuiditas_min_usd"]
        if cukup_data and (k["jaringan"], k["kontrak"]) not in dikenal:
            st["deteksi"].append({"nama": k["nama"], "jaringan": k["jaringan"], "kontrak": k["kontrak"], "pool": k["pool"],
                                  "waktu": now, "harga": k["harga"], "lolos": k["lolos"], "hasil": {}})

    hari = lambda ms: datetime.fromtimestamp(ms / 1000, h.WITA).date()
    semua = st["posisi"] + st["riwayat"]
    pernah = {(p["jaringan"], p["pool"]) for p in semua}
    jatah = c["maks_trade_per_hari"] - sum(hari(p["waktu_masuk"]) == hari(now) for p in semua)
    for k in sorted(kandidat, key=lambda k: (-k["skor"], -k["likuiditas"])):
        biaya = c["ukuran_posisi"] * (1 + biaya_sisi(c, k["likuiditas"], k["pajak"]) / 100)
        if jatah <= 0 or st["kas"] < biaya:
            break
        if not k["lolos"] or k["skor"] < c["skor_minimal"] or (k["jaringan"], k["pool"]) in pernah:
            continue
        pos = buka(k, now, c, k["pajak"], skor=k["skor"], alasan=k["alasan"], onchain=k["onchain"]["status"])
        st["posisi"].append(pos)
        st["kas"] -= c["ukuran_posisi"] * (1 + pos["biaya_sisi_pct"] / 100)
        jatah -= 1
        # pembanding harus sekelas (umur dan likuiditas sama syaratnya), hanya tanpa saringan lainnya
        acak = [x for x in kandidat if x["pool"] != k["pool"] and x["likuiditas"] >= c["likuiditas_min_usd"]
                and c["umur_min_jam"] <= x["umur_jam"] <= c["umur_maks_hari"] * 24]
        if acak:
            st["posisi_kontrol"].append(buka(random.choice(acak), now, c))

    ukur(st, now)
    st["deteksi"] = st["deteksi"][-2000:]
    st["kandidat"] = sorted(kandidat, key=lambda k: (not k["lolos"], -k["skor"]))
    st["kas"] = round(st["kas"], 4)
    st["equity"] = round(st["kas"] + sum(p["ukuran"] / p["masuk"] * p["harga_kini"] for p in st["posisi"]), 2)
    st["ringkasan"] = {"trade": h.ringkas_trade(st["riwayat"]), "trade_kontrol": h.ringkas_trade(st["riwayat_kontrol"]),
                       "lolos": h.ringkas([r for r in st["deteksi"] if r["lolos"]]),
                       "ditolak": h.ringkas([r for r in st["deteksi"] if not r["lolos"]])}
    st["config"], st["scan_terakhir"], st["galat"] = c, now, galat[-10:]
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, separators=(",", ":"))
    print(f"DEX: kandidat {len(kandidat)}, lolos {sum(k['lolos'] for k in kandidat)}, posisi {len(st['posisi'])}, equity {st['equity']}, galat {len(galat)}")
    for g in galat:
        print("  !", g)

if __name__ == "__main__":
    main()
