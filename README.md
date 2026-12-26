# HypeRadar

Memantau koin trending (CoinGecko) yang listing di Binance, meneliti profil, on-chain, dan beritanya,
melakukan paper trade pada kandidat terbaik, lalu membandingkan hasilnya dengan koin acak. Bukan saran beli.

## Pasang di GitHub
1. Buat repository baru bernama `HypeRadar` (Public), centang "Add a README".
2. Add file > Upload files: `hype.py`, `dex.py`, `mexc.py`, `config.json`, `index.html`, `README.md`. Commit.
3. Add file > Create new file. Ketik nama `.github/workflows/hyperadar.yml`,
   tempel isi file `hyperadar.yml`. Commit.
4. Settings > Pages > Deploy from a branch > `main` / `(root)` > Save.
5. Settings > Actions > General > Workflow permissions > "Read and write permissions" > Save.
6. Actions > HypeRadar > Run workflow. Tunggu sampai hijau, lalu buka
   `https://USERNAME.github.io/HypeRadar/`.

Jadwal otomatis GitHub sering terlambat. TP/SL tetap dihitung dari candle 1 menit, jadi hasilnya
tidak hilang, tetapi koin baru bisa terdeteksi telat.

## Aturan paper trade (config.json)
Modal $5000, $100 per posisi, TP 5%, SL 3%, maksimal ditahan 72 jam, 3 trade per hari, fee 0,1% per sisi,
skor minimal 60. Jangan ubah aturan selama periode pembuktian, supaya datanya bisa dibandingkan.

## Skor
| Poin | Syarat |
|---|---|
| 25 / 10 | Naik 24 jam -5% s/d +10% / 10% s/d 25% |
| 25 / 10 | Volume 1,2-3x rata-rata 7 hari / di bawah 1,2x |
| 10 | Porsi taker beli > 50% |
| 10 | Volume Binance ≥ $10 juta |
| 10 | Supply beredar ≥ 50% |
| 10 | Berita listing, kemitraan, atau upgrade |
| 10 | Peringkat trending 1-7 |

Ditolak bila: naik > 25%, volume < $2 juta, on-chain "bahaya", atau ada berita peretasan / delisting / hukum.

## Syarat lulus
Minimal 42 hari dan 50 trade selesai; rata-rata per trade positif; lebih baik dari trade acak; median 24 jam
koin trending di atas koin acak.

## Keterbatasan
- "Trending" adalah koin yang paling banyak dicari di CoinGecko, bukan percakapan media sosial.
- Cek on-chain hanya untuk token berkontrak (Ethereum, Solana, BSC, Base, Arbitrum, Polygon, Optimism,
  Avalanche). Koin native tidak dicek. "bersih" berarti tidak ada anomali yang tertangkap, bukan jaminan sehat.
  Data DEX hanya sebagian kecil transaksi koin yang listing di Binance.
- Unlock token dan kemitraan hanya terdeteksi bila muncul di judul berita.

## Jalur DEX (dex.py, data di dex.json)
Memantau pool trending GeckoTerminal di Ethereum, Solana, BSC, Base, Arbitrum, Polygon, Optimism, Avalanche.

Lolos bila: umur 1-30 hari, likuiditas >= $100 ribu, volume 24 jam >= $100 ribu, pembeli unik >= 300,
volume <= 10x likuiditas, <= 8 transaksi per dompet, naik 24 jam -20% s/d +100%, cek GoPlus "bersih",
10 dompet teratas <= 30%. Data on-chain tidak tersedia = ditolak.

Skor: 25 volume 1 jam terakhir di atas rata-rata 24 jam; 25 pembeli > penjual; 25 naik 24 jam -10% s/d +30%;
15 likuiditas >= $500 ribu; 10 top 10 dompet <= 15%. Beli bila skor >= 60, maksimal 3 per hari.

Trade: $100, TP 30%, SL 15%, maksimal 72 jam. Biaya per sisi = fee 0,3% + slippage (1% + dampak harga) + pajak token.
Rug (likuiditas tinggal <= 20% atau pool hilang) dicatat rugi 100%.
Pembanding: pool trending acak tanpa saringan, biaya sama.

Batasan: kunci likuiditas (LP lock) dan riwayat developer tidak dicek. Simulasi tetap bisa lebih indah dari
kenyataan (bot, kegagalan transaksi, token tidak bisa dijual).

## Jalur MEXC (mexc.py, data di mexc.json)
**Listing baru** (hanya yang listing setelah sistem mulai): lolos bila volume 5 menit pertama >= $50 ribu dan kontrak tidak
"bahaya". Maksimal 3 koin per hari, dipilih urut waktu listing. Koin yang sama "dibeli" 5 menit, 1 jam, dan 24 jam setelah
listing. Dihitung dari candle 5 menit, jadi scan yang terlambat tidak mengubah hasil, tetapi eksekusi asli di momen listing
bisa jauh lebih buruk dari simulasi (slippage dianggap 1,5% per sisi).

**Token lama** (listing > 8 hari): volume 24 jam >= $500 ribu dan 1,5-5x rata-rata 7 hari, naik 24 jam -5% s/d +15%,
spread <= 1%, market cap $5-500 juta, supply beredar >= 30%, cek on-chain tidak "bahaya" dan bisa dicek.
Maksimal 3 per hari, dibandingkan dengan token acak.

Trade: $100, TP 30%, SL 15%, maksimal 72 jam, fee 0,1% per sisi.
