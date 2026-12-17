# Stage-3B Trade Horizon & TP-Ladder Analysis

- Generated: **2026-12-17 17:27 IST**
- Window: signals 2021-12-17 → 2026-12-16 (data 2021-08-19 → 2026-12-18)
- Universe: 2445 requested / 2445 fetched
- Horizons: [3, 5, 15, 30, 50] sessions after entry (close vs entry price)
- TP ladder: TP1 +4.5% book45→BE, TP2 +10.0% book30→trail TP1, TP3 +18.0% ride25 (cost 0.25% round trip)
- Time ladder: TP1 = close of session 3, TP2 = close of session 5, TP3 = close of session 15 (book 45/30/25)
- Gate rule: full quantity, day-3 close ≥ entry+1R keeps the position (else sell at that close); ratchet floors BE d4 → +1R d8 → +2R d14 → +3R d22 (max with swing stop, never down); no partials

## A: repo v5 (live rules: gap5-8 Mon/Wed, ₹100-2k, wait<=4, deep touch, risk 3-25%)

- **n = 189** (expected — → **OK**)
- Win rate **72.0%** | PF gross **10.66** / net **9.85** | avg **+10.52%** (+1.68R) | avg hold 11.5d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 189 | 0 | +4.59 | +4.62 | 79.4 | 51.3 | 14.3 | 2.1 | 7.47 / 6.69 | 0.78 | 39.2 |
| 5 | 189 | 0 | +6.53 | +6.36 | 82.0 | 65.1 | 24.3 | 7.4 | 9.91 / 9.05 | 1.06 | 40.2 |
| 15 | 189 | 0 | +11.60 | +10.88 | 79.9 | 66.1 | 50.8 | 29.1 | 10.52 / 9.93 | 1.92 | 31.7 |
| 30 | 187 | 2 | +11.40 | +10.64 | 75.9 | 64.7 | 52.4 | 30.5 | 7.13 / 6.81 | 1.96 | 50.3 |
| 50 | 186 | 3 | +16.30 | +13.72 | 76.9 | 67.7 | 56.5 | 39.2 | 9.81 / 9.41 | 2.84 | 57.0 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 82.0%** · **TP2 61.4%** · **TP3 32.3%**
- Actual (no TP): {"n": 189, "win_rate_pct": 72.0, "avg_pct": 10.52, "median_pct": 8.91, "pf_gross": 10.66, "pf_net": 9.85, "sum_pct": 1988.6}
- With TP ladder: {"n": 189, "win_rate_pct": 82.5, "avg_pct": 5.28, "median_pct": 6.15, "pf_gross": 9.21, "pf_net": 8.33, "sum_pct": 997.1}
- Ladder outcomes: {"PARTIAL_EXIT": 86, "SL_HIT": 34, "TIME_EXIT": 69}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 189 | 72.0 | +10.52 | +8.91 | 10.66 / 9.85 | +1988.6 |
| price ladder (+4.5/10/18%) | 189 | 82.5 | +5.28 | +6.15 | 9.21 / 8.33 | +997.1 |
| time books on actual path | 189 | 79.4 | +6.60 | +6.55 | 10.14 / 9.19 | +1247.1 |
| time-ladder walk (SL→BE→trail) | 189 | 77.8 | +6.48 | +6.54 | 10.21 / 9.2 | +1224.2 |

- Book execution: walk survived to d3 **87.8%** · d5 **70.4%** · d15 **45.0%** · overlay avg books/trade **1.71**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 81, "SL_HIT": 23, "TIME_EXIT": 85}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 189 | 72.0 | +1.68 | 9.85 | +10.27 | -18.0 | 8.7 | 19.8 |
| gate+ratchet (as specified, no cap) | 189 | 76.2 | +1.30 | 10.11 | +7.12 | -9.0 | 9.2 | 23.0 |
| gate+ratchet + v6 15d cap | 189 | 76.2 | +1.29 | 10.01 | +7.04 | -9.0 | 8.7 | 19.8 |

- Gate split: **pass 71** · fail 95 · pre-gate stop 23
- Gate-fail sells at d3 close: n=95 avg +2.72% WR 80.0%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 58, "GATE_EXIT": 95, "SL_HIT": 36}

### MFE-capture grid (chandelier × floors × cap, gate off)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | capture% | kept10% |
|---|---|------|-------|--------|----------|---------|----------|---------|
| **actual (v6 baseline)** | 189 | 72.0 | +1.68 | 9.85 | +10.27 | -18.0 | 59.0 | 70.2 |
| chand=0R floors=none cap=15 | 189 | 72.0 | +1.68 | 9.85 | +10.27 | -18.0 | 59.0 | 70.2 |
| chand=0R floors=be cap=15 | 189 | 63.5 | +1.66 | 12.76 | +10.10 | -14.6 | 60.4 | 73.0 |
| chand=0R floors=be1 cap=15 | 189 | 66.7 | +1.64 | 13.62 | +9.86 | -9.8 | 60.9 | 67.6 |
| chand=0R floors=none cap=none | 189 | 71.4 | +1.63 | 9.4 | +9.81 | -15.7 | 48.1 | 61.1 |
| chand=0R floors=be1 cap=none | 189 | 66.7 | +1.63 | 13.52 | +9.78 | -7.8 | 52.0 | 65.8 |
| chand=0R floors=tiers cap=15 | 189 | 66.7 | +1.62 | 13.5 | +9.77 | -10.0 | 60.5 | 65.8 |
| chand=0R floors=be cap=none | 189 | 63.5 | +1.62 | 12.36 | +9.75 | -12.4 | 49.8 | 65.5 |
| chand=0R floors=tiers cap=none | 189 | 66.7 | +1.61 | 13.35 | +9.65 | -10.0 | 53.1 | 65.8 |
| chand=2R floors=none cap=15 | 189 | 73.0 | +1.46 | 9.68 | +9.25 | -12.1 | 56.3 | 66.7 |
| chand=2R floors=be cap=15 | 189 | 67.2 | +1.45 | 12.61 | +9.13 | -8.5 | 57.8 | 69.3 |

_capture% = Σexit / ΣMFE (share of favorable excursion booked); kept10% = trades with MFE ≥10% that finished ≥+10%. All 36 combos in the JSON._

## B: loose pre-validation (wait<=10, any DOW/price, no risk band, EMA9-only touches)

- **n = 1744** (expected 3375 → **DELTA -1631 vs PDF 3375**)
- Win rate **33.5%** | PF gross **1.55** / net **1.42** | avg **+1.42%** (+0.26R) | avg hold 7.4d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 1739 | 5 | +0.96 | +0.32 | 52.8 | 21.2 | 6.8 | 0.9 | 1.59 / 1.41 | 0.2 | 60.9 |
| 5 | 1737 | 7 | +1.26 | +0.12 | 51.2 | 25.9 | 10.7 | 3.7 | 1.6 / 1.45 | 0.23 | 57.3 |
| 15 | 1724 | 20 | +3.08 | +1.44 | 55.7 | 39.0 | 24.7 | 11.0 | 1.97 / 1.86 | 0.61 | 44.5 |
| 30 | 1695 | 49 | +4.37 | +2.24 | 56.1 | 43.6 | 30.8 | 17.8 | 2.05 / 1.97 | 0.83 | 52.6 |
| 50 | 1678 | 66 | +9.01 | +4.97 | 60.6 | 50.9 | 40.8 | 27.7 | 3.27 / 3.15 | 1.94 | 58.4 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 51.9%** · **TP2 25.7%** · **TP3 11.4%**
- Actual (no TP): {"n": 1737, "win_rate_pct": 33.4, "avg_pct": 1.41, "median_pct": -1.92, "pf_gross": 1.54, "pf_net": 1.42, "sum_pct": 2454.4}
- With TP ladder: {"n": 1737, "win_rate_pct": 51.5, "avg_pct": 0.8, "median_pct": 1.52, "pf_gross": 1.44, "pf_net": 1.28, "sum_pct": 1394.2}
- Ladder outcomes: {"OPEN": 7, "PARTIAL_EXIT": 690, "SL_HIT": 831, "TIME_EXIT": 216}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 1737 | 33.4 | +1.41 | -1.92 | 1.54 / 1.42 | +2454.4 |
| price ladder (+4.5/10/18%) | 1737 | 51.5 | +0.80 | +1.52 | 1.44 / 1.28 | +1394.2 |
| time books on actual path | 1737 | 43.6 | +0.95 | -0.98 | 1.5 / 1.34 | +1645.6 |
| time-ladder walk (SL→BE→trail) | 1737 | 45.8 | +0.95 | -0.43 | 1.55 / 1.37 | +1641.7 |

- Book execution: walk survived to d3 **67.9%** · d5 **30.5%** · d15 **13.5%** · overlay avg books/trade **1.22**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 945, "SL_HIT": 557, "TIME_EXIT": 235}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 1737 | 33.4 | +0.25 | 1.42 | +1.16 | -243.3 | 16.2 | 30.7 |
| gate+ratchet (as specified, no cap) | 1736 | 43.3 | +0.21 | 1.45 | +0.82 | -119.5 | 18.9 | 39.1 |
| gate+ratchet + v6 15d cap | 1737 | 43.3 | +0.22 | 1.47 | +0.85 | -119.5 | 15.9 | 30.7 |

- Gate split: **pass 305** · fail 875 · pre-gate stop 557
- Gate-fail sells at d3 close: n=875 avg +0.79% WR 57.9%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 442, "GATE_EXIT": 875, "SL_HIT": 419}

## C: mid (gap5-8 Mon/Wed, ₹100-2k, wait<=4, NO deep-touch, NO risk cap)

- **n = 257** (expected 337 → **DELTA -80 vs PDF 337**)
- Win rate **64.2%** | PF gross **6.43** / net **5.99** | avg **+8.56%** (+1.43R) | avg hold 10.9d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 256 | 1 | +3.84 | +4.04 | 73.4 | 46.5 | 12.5 | 1.6 | 5.31 / 4.74 | 0.67 | 42.2 |
| 5 | 256 | 1 | +5.39 | +5.75 | 76.2 | 57.8 | 21.5 | 5.9 | 6.06 / 5.56 | 0.88 | 43.4 |
| 15 | 256 | 1 | +10.20 | +9.28 | 76.2 | 63.3 | 46.5 | 24.6 | 8.33 / 7.84 | 1.76 | 35.9 |
| 30 | 253 | 4 | +10.03 | +8.83 | 71.1 | 60.1 | 47.4 | 28.1 | 5.59 / 5.34 | 1.77 | 50.6 |
| 50 | 251 | 6 | +15.40 | +12.95 | 75.7 | 64.5 | 53.8 | 37.1 | 9.19 / 8.8 | 2.76 | 58.6 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 78.2%** · **TP2 54.1%** · **TP3 27.6%**
- Actual (no TP): {"n": 256, "win_rate_pct": 64.5, "avg_pct": 8.6, "median_pct": 6.07, "pf_gross": 6.43, "pf_net": 5.99, "sum_pct": 2200.4}
- With TP ladder: {"n": 256, "win_rate_pct": 78.9, "avg_pct": 4.46, "median_pct": 6.15, "pf_gross": 6.33, "pf_net": 5.73, "sum_pct": 1142.5}
- Ladder outcomes: {"OPEN": 1, "PARTIAL_EXIT": 119, "SL_HIT": 55, "TIME_EXIT": 82}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 256 | 64.5 | +8.60 | +6.07 | 6.43 / 5.99 | +2200.4 |
| price ladder (+4.5/10/18%) | 256 | 78.9 | +4.46 | +6.15 | 6.33 / 5.73 | +1142.5 |
| time books on actual path | 256 | 72.7 | +5.45 | +5.23 | 6.72 / 6.09 | +1395.9 |
| time-ladder walk (SL→BE→trail) | 256 | 72.3 | +5.39 | +4.75 | 7.28 / 6.53 | +1379.0 |

- Book execution: walk survived to d3 **86.7%** · d5 **62.5%** · d15 **39.8%** · overlay avg books/trade **1.66**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 120, "SL_HIT": 34, "TIME_EXIT": 102}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 256 | 64.5 | +1.44 | 5.99 | +8.35 | -39.8 | 9.4 | 19.8 |
| gate+ratchet (as specified, no cap) | 256 | 69.5 | +1.10 | 7.07 | +5.83 | -16.0 | 9.8 | 23.0 |
| gate+ratchet + v6 15d cap | 256 | 69.5 | +1.12 | 7.17 | +5.92 | -16.0 | 9.3 | 19.8 |

- Gate split: **pass 91** · fail 131 · pre-gate stop 34
- Gate-fail sells at d3 close: n=131 avg +2.02% WR 71.0%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 66, "GATE_EXIT": 131, "SL_HIT": 59}

## D: A minus deep-touch (EMA9-only touches allowed; risk 3-25% kept)

- **n = 257** (expected — → **OK**)
- Win rate **64.2%** | PF gross **6.43** / net **5.99** | avg **+8.56%** (+1.43R) | avg hold 10.9d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 256 | 1 | +3.84 | +4.04 | 73.4 | 46.5 | 12.5 | 1.6 | 5.31 / 4.74 | 0.67 | 42.2 |
| 5 | 256 | 1 | +5.39 | +5.75 | 76.2 | 57.8 | 21.5 | 5.9 | 6.06 / 5.56 | 0.88 | 43.4 |
| 15 | 256 | 1 | +10.20 | +9.28 | 76.2 | 63.3 | 46.5 | 24.6 | 8.33 / 7.84 | 1.76 | 35.9 |
| 30 | 253 | 4 | +10.03 | +8.83 | 71.1 | 60.1 | 47.4 | 28.1 | 5.59 / 5.34 | 1.77 | 50.6 |
| 50 | 251 | 6 | +15.40 | +12.95 | 75.7 | 64.5 | 53.8 | 37.1 | 9.19 / 8.8 | 2.76 | 58.6 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 78.2%** · **TP2 54.1%** · **TP3 27.6%**
- Actual (no TP): {"n": 256, "win_rate_pct": 64.5, "avg_pct": 8.6, "median_pct": 6.07, "pf_gross": 6.43, "pf_net": 5.99, "sum_pct": 2200.4}
- With TP ladder: {"n": 256, "win_rate_pct": 78.9, "avg_pct": 4.46, "median_pct": 6.15, "pf_gross": 6.33, "pf_net": 5.73, "sum_pct": 1142.5}
- Ladder outcomes: {"OPEN": 1, "PARTIAL_EXIT": 119, "SL_HIT": 55, "TIME_EXIT": 82}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 256 | 64.5 | +8.60 | +6.07 | 6.43 / 5.99 | +2200.4 |
| price ladder (+4.5/10/18%) | 256 | 78.9 | +4.46 | +6.15 | 6.33 / 5.73 | +1142.5 |
| time books on actual path | 256 | 72.7 | +5.45 | +5.23 | 6.72 / 6.09 | +1395.9 |
| time-ladder walk (SL→BE→trail) | 256 | 72.3 | +5.39 | +4.75 | 7.28 / 6.53 | +1379.0 |

- Book execution: walk survived to d3 **86.7%** · d5 **62.5%** · d15 **39.8%** · overlay avg books/trade **1.66**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 120, "SL_HIT": 34, "TIME_EXIT": 102}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 256 | 64.5 | +1.44 | 5.99 | +8.35 | -39.8 | 9.4 | 19.8 |
| gate+ratchet (as specified, no cap) | 256 | 69.5 | +1.10 | 7.07 | +5.83 | -16.0 | 9.8 | 23.0 |
| gate+ratchet + v6 15d cap | 256 | 69.5 | +1.12 | 7.17 | +5.92 | -16.0 | 9.3 | 19.8 |

- Gate split: **pass 91** · fail 131 · pre-gate stop 34
- Gate-fail sells at d3 close: n=131 avg +2.02% WR 71.0%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 66, "GATE_EXIT": 131, "SL_HIT": 59}

## E: A minus risk cap (stops >25% allowed; deep touch kept)

- **n = 189** (expected — → **OK**)
- Win rate **72.0%** | PF gross **10.66** / net **9.85** | avg **+10.52%** (+1.68R) | avg hold 11.5d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 189 | 0 | +4.59 | +4.62 | 79.4 | 51.3 | 14.3 | 2.1 | 7.47 / 6.69 | 0.78 | 39.2 |
| 5 | 189 | 0 | +6.53 | +6.36 | 82.0 | 65.1 | 24.3 | 7.4 | 9.91 / 9.05 | 1.06 | 40.2 |
| 15 | 189 | 0 | +11.60 | +10.88 | 79.9 | 66.1 | 50.8 | 29.1 | 10.52 / 9.93 | 1.92 | 31.7 |
| 30 | 187 | 2 | +11.40 | +10.64 | 75.9 | 64.7 | 52.4 | 30.5 | 7.13 / 6.81 | 1.96 | 50.3 |
| 50 | 186 | 3 | +16.30 | +13.72 | 76.9 | 67.7 | 56.5 | 39.2 | 9.81 / 9.41 | 2.84 | 57.0 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 82.0%** · **TP2 61.4%** · **TP3 32.3%**
- Actual (no TP): {"n": 189, "win_rate_pct": 72.0, "avg_pct": 10.52, "median_pct": 8.91, "pf_gross": 10.66, "pf_net": 9.85, "sum_pct": 1988.6}
- With TP ladder: {"n": 189, "win_rate_pct": 82.5, "avg_pct": 5.28, "median_pct": 6.15, "pf_gross": 9.21, "pf_net": 8.33, "sum_pct": 997.1}
- Ladder outcomes: {"PARTIAL_EXIT": 86, "SL_HIT": 34, "TIME_EXIT": 69}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 189 | 72.0 | +10.52 | +8.91 | 10.66 / 9.85 | +1988.6 |
| price ladder (+4.5/10/18%) | 189 | 82.5 | +5.28 | +6.15 | 9.21 / 8.33 | +997.1 |
| time books on actual path | 189 | 79.4 | +6.60 | +6.55 | 10.14 / 9.19 | +1247.1 |
| time-ladder walk (SL→BE→trail) | 189 | 77.8 | +6.48 | +6.54 | 10.21 / 9.2 | +1224.2 |

- Book execution: walk survived to d3 **87.8%** · d5 **70.4%** · d15 **45.0%** · overlay avg books/trade **1.71**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 81, "SL_HIT": 23, "TIME_EXIT": 85}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 189 | 72.0 | +1.68 | 9.85 | +10.27 | -18.0 | 8.7 | 19.8 |
| gate+ratchet (as specified, no cap) | 189 | 76.2 | +1.30 | 10.11 | +7.12 | -9.0 | 9.2 | 23.0 |
| gate+ratchet + v6 15d cap | 189 | 76.2 | +1.29 | 10.01 | +7.04 | -9.0 | 8.7 | 19.8 |

- Gate split: **pass 71** · fail 95 · pre-gate stop 23
- Gate-fail sells at d3 close: n=95 avg +2.72% WR 80.0%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 58, "GATE_EXIT": 95, "SL_HIT": 36}

_Elapsed 237.2s · engine: zero-look-ahead Stage-3B walk-forward_