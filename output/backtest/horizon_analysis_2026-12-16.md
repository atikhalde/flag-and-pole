# Stage-3B Trade Horizon & TP-Ladder Analysis

- Generated: **2026-12-17 05:03 IST**
- Window: signals 2021-12-17 → 2026-12-16 (data 2021-08-19 → 2026-12-18)
- Universe: 2445 requested / 2442 fetched
- Horizons: [3, 5, 15, 30, 50] sessions after entry (close vs entry price)
- TP ladder: TP1 +4.5% book45→BE, TP2 +10.0% book30→trail TP1, TP3 +18.0% ride25 (cost 0.25% round trip)

## A: repo v5 (live rules: gap5-8 Mon/Wed, ₹100-2k, wait<=4, deep touch, risk 3-25%)

- **n = 280** (expected — → **OK**)
- Win rate **63.2%** | PF gross **6.14** / net **5.69** | avg **+7.94%** (+1.32R) | avg hold 13.6d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------------|
| 3 | 279 | 1 | +3.90 | +3.89 | 72.4 | 46.2 | 15.8 | 2.2 | 44.4 |
| 5 | 279 | 1 | +5.37 | +5.73 | 74.9 | 56.6 | 23.3 | 6.8 | 49.1 |
| 15 | 279 | 1 | +9.64 | +7.84 | 74.6 | 59.1 | 44.4 | 25.4 | 64.9 |
| 30 | 274 | 6 | +9.37 | +7.62 | 70.8 | 58.8 | 45.6 | 27.4 | 52.2 |
| 50 | 272 | 8 | +13.39 | +11.79 | 72.4 | 64.3 | 52.6 | 36.0 | 54.4 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 75.7%** · **TP2 55.7%** · **TP3 32.1%**
- Actual (no TP): {"n": 279, "win_rate_pct": 63.4, "avg_pct": 7.97, "median_pct": 4.8, "pf_gross": 6.14, "pf_net": 5.69, "sum_pct": 2223.9}
- With TP ladder: {"n": 279, "win_rate_pct": 76.0, "avg_pct": 4.18, "median_pct": 6.15, "pf_gross": 4.84, "pf_net": 4.42, "sum_pct": 1165.4}
- Ladder outcomes: {"OPEN": 1, "PARTIAL_EXIT": 212, "SL_HIT": 67}

## B: loose pre-validation (wait<=10, any DOW/price, no risk band, EMA9-only touches)

- **n = 3370** (expected 3375 → **OK**)
- Win rate **29.3%** | PF gross **1.23** / net **1.14** | avg **+0.70%** (+0.16R) | avg hold 8.2d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------------|
| 3 | 3364 | 6 | +0.56 | -0.16 | 47.9 | 20.8 | 7.4 | 1.2 | 64.3 |
| 5 | 3361 | 9 | +0.74 | -0.36 | 47.4 | 24.6 | 10.7 | 3.5 | 61.3 |
| 15 | 3331 | 39 | +2.16 | +0.12 | 50.7 | 35.5 | 22.7 | 10.6 | 56.6 |
| 30 | 3254 | 116 | +2.83 | +0.33 | 50.9 | 39.2 | 27.5 | 16.2 | 50.6 |
| 50 | 3213 | 157 | +5.80 | +1.63 | 53.8 | 44.0 | 34.5 | 23.2 | 52.8 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 51.7%** · **TP2 25.4%** · **TP3 12.4%**
- Actual (no TP): {"n": 3355, "win_rate_pct": 29.1, "avg_pct": 0.68, "median_pct": -2.46, "pf_gross": 1.22, "pf_net": 1.13, "sum_pct": 2282.0}
- With TP ladder: {"n": 3355, "win_rate_pct": 50.4, "avg_pct": 0.37, "median_pct": 0.27, "pf_gross": 1.18, "pf_net": 1.05, "sum_pct": 1252.7}
- Ladder outcomes: {"OPEN": 11, "PARTIAL_EXIT": 1735, "SL_HIT": 1622, "TIME_EXIT": 2}

## C: mid (gap5-8 Mon/Wed, ₹100-2k, wait<=4, NO deep-touch, NO risk cap)

- **n = 383** (expected 337 → **DELTA +46 vs PDF 337**)
- Win rate **55.9%** | PF gross **3.84** / net **3.58** | avg **+5.92%** (+1.02R) | avg hold 12.7d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------------|
| 3 | 382 | 1 | +3.07 | +3.25 | 67.0 | 41.6 | 13.1 | 1.6 | 47.6 |
| 5 | 382 | 1 | +4.18 | +4.45 | 69.1 | 49.7 | 20.2 | 5.5 | 52.1 |
| 15 | 382 | 1 | +8.15 | +6.89 | 70.4 | 55.8 | 40.6 | 21.7 | 66.5 |
| 30 | 375 | 8 | +7.67 | +6.06 | 65.6 | 54.4 | 41.9 | 24.8 | 53.1 |
| 50 | 372 | 11 | +12.00 | +9.67 | 69.6 | 59.9 | 49.2 | 33.3 | 56.7 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 71.8%** · **TP2 48.6%** · **TP3 26.6%**
- Actual (no TP): {"n": 382, "win_rate_pct": 56.0, "avg_pct": 5.94, "median_pct": 1.8, "pf_gross": 3.84, "pf_net": 3.58, "sum_pct": 2268.5}
- With TP ladder: {"n": 382, "win_rate_pct": 71.7, "avg_pct": 3.23, "median_pct": 3.0, "pf_gross": 3.34, "pf_net": 3.05, "sum_pct": 1232.6}
- Ladder outcomes: {"OPEN": 1, "PARTIAL_EXIT": 275, "SL_HIT": 107}

_Elapsed 175.3s · engine: zero-look-ahead Stage-3B walk-forward_