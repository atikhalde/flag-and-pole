# Stage-3B Trade Horizon & TP-Ladder Analysis

- Generated: **2026-12-17 15:14 IST**
- Window: signals 2021-12-17 → 2026-12-16 (data 2021-08-19 → 2026-12-18)
- Universe: 2445 requested / 2445 fetched
- Horizons: [3, 5, 15, 30, 50] sessions after entry (close vs entry price)
- TP ladder: TP1 +4.5% book45→BE, TP2 +10.0% book30→trail TP1, TP3 +18.0% ride25 (cost 0.25% round trip)
- Time ladder: TP1 = close of session 3, TP2 = close of session 5, TP3 = close of session 15 (book 45/30/25)
- Gate rule: full quantity, day-3 close ≥ entry+1R keeps the position (else sell at that close); ratchet floors BE d4 → +1R d8 → +2R d14 → +3R d22 (max with swing stop, never down); no partials

## A: repo v5 (live rules: gap5-8 Mon/Wed, ₹100-2k, wait<=4, deep touch, risk 3-25%)

- **n = 190** (expected — → **OK**)
- Win rate **72.1%** | PF gross **10.66** / net **9.86** | avg **+10.47%** (+1.68R) | avg hold 11.4d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 190 | 0 | +4.59 | +4.66 | 79.5 | 51.6 | 14.2 | 2.1 | 7.5 / 6.72 | 0.78 | 39.5 |
| 5 | 190 | 0 | +6.52 | +6.30 | 82.1 | 65.3 | 24.2 | 7.4 | 9.95 / 9.08 | 1.05 | 40.5 |
| 15 | 190 | 0 | +11.53 | +10.48 | 79.5 | 65.8 | 50.5 | 28.9 | 10.46 / 9.88 | 1.91 | 31.6 |
| 30 | 188 | 2 | +11.49 | +10.73 | 76.1 | 64.9 | 52.7 | 30.9 | 7.21 / 6.88 | 1.98 | 50.5 |
| 50 | 187 | 3 | +16.38 | +13.76 | 77.0 | 67.9 | 56.7 | 39.6 | 9.89 / 9.49 | 2.85 | 57.2 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 82.1%** · **TP2 61.6%** · **TP3 32.1%**
- Actual (no TP): {"n": 190, "win_rate_pct": 72.1, "avg_pct": 10.47, "median_pct": 8.88, "pf_gross": 10.66, "pf_net": 9.86, "sum_pct": 1989.8}
- With TP ladder: {"n": 190, "win_rate_pct": 82.6, "avg_pct": 5.28, "median_pct": 6.15, "pf_gross": 9.26, "pf_net": 8.37, "sum_pct": 1003.3}
- Ladder outcomes: {"PARTIAL_EXIT": 87, "SL_HIT": 34, "TIME_EXIT": 69}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 190 | 72.1 | +10.47 | +8.88 | 10.66 / 9.86 | +1989.8 |
| price ladder (+4.5/10/18%) | 190 | 82.6 | +5.28 | +6.15 | 9.26 / 8.37 | +1003.3 |
| time books on actual path | 190 | 79.5 | +6.58 | +6.54 | 10.17 / 9.21 | +1251.0 |
| time-ladder walk (SL→BE→trail) | 190 | 77.9 | +6.46 | +6.48 | 10.24 / 9.22 | +1228.1 |

- Book execution: walk survived to d3 **87.9%** · d5 **70.5%** · d15 **44.7%** · overlay avg books/trade **1.71**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 82, "SL_HIT": 23, "TIME_EXIT": 85}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 190 | 72.1 | +1.68 | 9.86 | +10.22 | -18.0 | 8.7 | 19.8 |
| gate+ratchet (as specified, no cap) | 190 | 76.3 | +1.30 | 10.14 | +7.11 | -9.0 | 9.2 | 23.0 |
| gate+ratchet + v6 15d cap | 190 | 76.3 | +1.29 | 10.04 | +7.03 | -9.0 | 8.7 | 19.8 |

- Gate split: **pass 71** · fail 96 · pre-gate stop 23
- Gate-fail sells at d3 close: n=96 avg +2.75% WR 80.2%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 58, "GATE_EXIT": 96, "SL_HIT": 36}

### MFE-capture grid (chandelier × floors × cap, gate off)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | capture% | kept10% |
|---|---|------|-------|--------|----------|---------|----------|---------|
| **actual (v6 baseline)** | 190 | 72.1 | +1.68 | 9.86 | +10.22 | -18.0 | 58.7 | 69.6 |
| chand=0R floors=none cap=15 | 190 | 72.1 | +1.68 | 9.86 | +10.22 | -18.0 | 58.7 | 69.6 |
| chand=0R floors=be cap=15 | 190 | 63.7 | +1.66 | 12.77 | +10.05 | -14.6 | 60.1 | 72.4 |
| chand=0R floors=be1 cap=15 | 190 | 66.8 | +1.63 | 13.64 | +9.82 | -9.8 | 60.7 | 67.0 |
| chand=0R floors=none cap=none | 190 | 71.6 | +1.62 | 9.4 | +9.76 | -15.7 | 47.9 | 60.6 |
| chand=0R floors=be1 cap=none | 190 | 66.8 | +1.63 | 13.53 | +9.74 | -7.8 | 51.8 | 65.2 |
| chand=0R floors=tiers cap=15 | 190 | 66.8 | +1.62 | 13.52 | +9.73 | -10.0 | 60.3 | 65.2 |
| chand=0R floors=be cap=none | 190 | 63.7 | +1.62 | 12.37 | +9.71 | -12.4 | 49.6 | 65.0 |
| chand=0R floors=tiers cap=none | 190 | 66.8 | +1.60 | 13.37 | +9.61 | -10.0 | 52.9 | 65.2 |
| chand=2R floors=none cap=15 | 190 | 73.2 | +1.46 | 9.71 | +9.23 | -12.1 | 56.2 | 66.1 |
| chand=2R floors=be cap=15 | 190 | 67.4 | +1.45 | 12.65 | +9.11 | -8.5 | 57.6 | 68.7 |

_capture% = Σexit / ΣMFE (share of favorable excursion booked); kept10% = trades with MFE ≥10% that finished ≥+10%. All 36 combos in the JSON._

## B: loose pre-validation (wait<=10, any DOW/price, no risk band, EMA9-only touches)

- **n = 2008** (expected 3375 → **DELTA -1367 vs PDF 3375**)
- Win rate **32.1%** | PF gross **1.36** / net **1.26** | avg **+1.01%** (+0.20R) | avg hold 7.3d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 2003 | 5 | +0.80 | +0.12 | 51.2 | 20.6 | 6.8 | 1.1 | 1.46 / 1.3 | 0.17 | 62.0 |
| 5 | 2000 | 8 | +1.04 | -0.03 | 49.8 | 25.3 | 10.2 | 3.5 | 1.47 / 1.33 | 0.18 | 58.4 |
| 15 | 1983 | 25 | +2.63 | +0.86 | 53.8 | 37.2 | 23.3 | 10.4 | 1.79 / 1.69 | 0.53 | 45.1 |
| 30 | 1947 | 61 | +3.76 | +1.54 | 54.4 | 42.1 | 29.5 | 16.8 | 1.85 / 1.78 | 0.74 | 52.5 |
| 50 | 1922 | 86 | +8.17 | +3.92 | 58.7 | 48.9 | 39.2 | 26.4 | 2.89 / 2.79 | 1.79 | 57.6 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 51.6%** · **TP2 25.0%** · **TP3 11.0%**
- Actual (no TP): {"n": 2001, "win_rate_pct": 32.0, "avg_pct": 1.0, "median_pct": -2.11, "pf_gross": 1.36, "pf_net": 1.25, "sum_pct": 1994.0}
- With TP ladder: {"n": 2001, "win_rate_pct": 50.9, "avg_pct": 0.59, "median_pct": 0.91, "pf_gross": 1.3, "pf_net": 1.16, "sum_pct": 1176.8}
- Ladder outcomes: {"OPEN": 7, "PARTIAL_EXIT": 815, "SL_HIT": 964, "TIME_EXIT": 222}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 2001 | 32.0 | +1.00 | -2.11 | 1.36 / 1.25 | +1994.0 |
| price ladder (+4.5/10/18%) | 2001 | 50.9 | +0.59 | +0.91 | 1.3 / 1.16 | +1176.8 |
| time books on actual path | 2001 | 41.7 | +0.70 | -1.18 | 1.35 / 1.21 | +1409.6 |
| time-ladder walk (SL→BE→trail) | 2001 | 44.3 | +0.73 | -0.61 | 1.4 / 1.24 | +1468.4 |

- Book execution: walk survived to d3 **67.2%** · d5 **29.2%** · d15 **12.3%** · overlay avg books/trade **1.2**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 1098, "SL_HIT": 657, "TIME_EXIT": 246}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 2001 | 32.0 | +0.20 | 1.25 | +0.75 | -270.4 | 16.8 | 30.7 |
| gate+ratchet (as specified, no cap) | 2000 | 42.0 | +0.17 | 1.28 | +0.55 | -139.6 | 18.9 | 39.1 |
| gate+ratchet + v6 15d cap | 2001 | 42.0 | +0.17 | 1.3 | +0.59 | -139.6 | 16.6 | 30.7 |

- Gate split: **pass 342** · fail 1002 · pre-gate stop 657
- Gate-fail sells at d3 close: n=1002 avg +0.63% WR 56.6%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 504, "GATE_EXIT": 1002, "SL_HIT": 494}

## C: mid (gap5-8 Mon/Wed, ₹100-2k, wait<=4, NO deep-touch, NO risk cap)

- **n = 269** (expected 337 → **DELTA -68 vs PDF 337**)
- Win rate **62.8%** | PF gross **5.86** / net **5.46** | avg **+8.09%** (+1.37R) | avg hold 10.8d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 268 | 1 | +3.65 | +3.95 | 72.8 | 45.5 | 11.9 | 1.5 | 4.73 / 4.24 | 0.64 | 43.7 |
| 5 | 268 | 1 | +5.11 | +5.66 | 75.0 | 56.7 | 20.5 | 5.6 | 5.41 / 4.97 | 0.84 | 44.8 |
| 15 | 268 | 1 | +9.51 | +8.81 | 74.6 | 60.8 | 44.8 | 23.5 | 6.73 / 6.37 | 1.65 | 36.2 |
| 30 | 265 | 4 | +9.34 | +8.21 | 69.4 | 58.9 | 46.0 | 27.2 | 4.68 / 4.47 | 1.66 | 50.2 |
| 50 | 263 | 6 | +14.68 | +12.45 | 74.1 | 63.1 | 52.9 | 36.5 | 7.43 / 7.14 | 2.65 | 57.8 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 77.7%** · **TP2 52.8%** · **TP3 26.4%**
- Actual (no TP): {"n": 268, "win_rate_pct": 63.1, "avg_pct": 8.12, "median_pct": 4.81, "pf_gross": 5.86, "pf_net": 5.46, "sum_pct": 2175.3}
- With TP ladder: {"n": 268, "win_rate_pct": 78.4, "avg_pct": 4.27, "median_pct": 6.12, "pf_gross": 5.75, "pf_net": 5.22, "sum_pct": 1144.1}
- Ladder outcomes: {"OPEN": 1, "PARTIAL_EXIT": 127, "SL_HIT": 59, "TIME_EXIT": 82}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 268 | 63.1 | +8.12 | +4.81 | 5.86 / 5.46 | +2175.3 |
| price ladder (+4.5/10/18%) | 268 | 78.4 | +4.27 | +6.12 | 5.75 / 5.22 | +1144.1 |
| time books on actual path | 268 | 71.3 | +5.19 | +4.75 | 6.12 / 5.54 | +1391.8 |
| time-ladder walk (SL→BE→trail) | 268 | 71.3 | +5.14 | +4.44 | 6.7 / 6.01 | +1376.7 |

- Book execution: walk survived to d3 **86.6%** · d5 **61.2%** · d15 **38.1%** · overlay avg books/trade **1.65**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 130, "SL_HIT": 36, "TIME_EXIT": 102}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 268 | 63.1 | +1.37 | 5.46 | +7.87 | -41.5 | 9.4 | 19.8 |
| gate+ratchet (as specified, no cap) | 268 | 69.0 | +1.05 | 6.52 | +5.55 | -17.7 | 9.8 | 23.0 |
| gate+ratchet + v6 15d cap | 268 | 69.0 | +1.08 | 6.61 | +5.64 | -17.7 | 9.3 | 19.8 |

- Gate split: **pass 93** · fail 139 · pre-gate stop 36
- Gate-fail sells at d3 close: n=139 avg +1.88% WR 70.5%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 68, "GATE_EXIT": 139, "SL_HIT": 61}

## D: A minus deep-touch (EMA9-only touches allowed; risk 3-25% kept)

- **n = 269** (expected — → **OK**)
- Win rate **62.8%** | PF gross **5.86** / net **5.46** | avg **+8.09%** (+1.37R) | avg hold 10.8d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 268 | 1 | +3.65 | +3.95 | 72.8 | 45.5 | 11.9 | 1.5 | 4.73 / 4.24 | 0.64 | 43.7 |
| 5 | 268 | 1 | +5.11 | +5.66 | 75.0 | 56.7 | 20.5 | 5.6 | 5.41 / 4.97 | 0.84 | 44.8 |
| 15 | 268 | 1 | +9.51 | +8.81 | 74.6 | 60.8 | 44.8 | 23.5 | 6.73 / 6.37 | 1.65 | 36.2 |
| 30 | 265 | 4 | +9.34 | +8.21 | 69.4 | 58.9 | 46.0 | 27.2 | 4.68 / 4.47 | 1.66 | 50.2 |
| 50 | 263 | 6 | +14.68 | +12.45 | 74.1 | 63.1 | 52.9 | 36.5 | 7.43 / 7.14 | 2.65 | 57.8 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 77.7%** · **TP2 52.8%** · **TP3 26.4%**
- Actual (no TP): {"n": 268, "win_rate_pct": 63.1, "avg_pct": 8.12, "median_pct": 4.81, "pf_gross": 5.86, "pf_net": 5.46, "sum_pct": 2175.3}
- With TP ladder: {"n": 268, "win_rate_pct": 78.4, "avg_pct": 4.27, "median_pct": 6.12, "pf_gross": 5.75, "pf_net": 5.22, "sum_pct": 1144.1}
- Ladder outcomes: {"OPEN": 1, "PARTIAL_EXIT": 127, "SL_HIT": 59, "TIME_EXIT": 82}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 268 | 63.1 | +8.12 | +4.81 | 5.86 / 5.46 | +2175.3 |
| price ladder (+4.5/10/18%) | 268 | 78.4 | +4.27 | +6.12 | 5.75 / 5.22 | +1144.1 |
| time books on actual path | 268 | 71.3 | +5.19 | +4.75 | 6.12 / 5.54 | +1391.8 |
| time-ladder walk (SL→BE→trail) | 268 | 71.3 | +5.14 | +4.44 | 6.7 / 6.01 | +1376.7 |

- Book execution: walk survived to d3 **86.6%** · d5 **61.2%** · d15 **38.1%** · overlay avg books/trade **1.65**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 130, "SL_HIT": 36, "TIME_EXIT": 102}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 268 | 63.1 | +1.37 | 5.46 | +7.87 | -41.5 | 9.4 | 19.8 |
| gate+ratchet (as specified, no cap) | 268 | 69.0 | +1.05 | 6.52 | +5.55 | -17.7 | 9.8 | 23.0 |
| gate+ratchet + v6 15d cap | 268 | 69.0 | +1.08 | 6.61 | +5.64 | -17.7 | 9.3 | 19.8 |

- Gate split: **pass 93** · fail 139 · pre-gate stop 36
- Gate-fail sells at d3 close: n=139 avg +1.88% WR 70.5%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 68, "GATE_EXIT": 139, "SL_HIT": 61}

## E: A minus risk cap (stops >25% allowed; deep touch kept)

- **n = 190** (expected — → **OK**)
- Win rate **72.1%** | PF gross **10.66** / net **9.86** | avg **+10.47%** (+1.68R) | avg hold 11.4d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 190 | 0 | +4.59 | +4.66 | 79.5 | 51.6 | 14.2 | 2.1 | 7.5 / 6.72 | 0.78 | 39.5 |
| 5 | 190 | 0 | +6.52 | +6.30 | 82.1 | 65.3 | 24.2 | 7.4 | 9.95 / 9.08 | 1.05 | 40.5 |
| 15 | 190 | 0 | +11.53 | +10.48 | 79.5 | 65.8 | 50.5 | 28.9 | 10.46 / 9.88 | 1.91 | 31.6 |
| 30 | 188 | 2 | +11.49 | +10.73 | 76.1 | 64.9 | 52.7 | 30.9 | 7.21 / 6.88 | 1.98 | 50.5 |
| 50 | 187 | 3 | +16.38 | +13.76 | 77.0 | 67.9 | 56.7 | 39.6 | 9.89 / 9.49 | 2.85 | 57.2 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 82.1%** · **TP2 61.6%** · **TP3 32.1%**
- Actual (no TP): {"n": 190, "win_rate_pct": 72.1, "avg_pct": 10.47, "median_pct": 8.88, "pf_gross": 10.66, "pf_net": 9.86, "sum_pct": 1989.8}
- With TP ladder: {"n": 190, "win_rate_pct": 82.6, "avg_pct": 5.28, "median_pct": 6.15, "pf_gross": 9.26, "pf_net": 8.37, "sum_pct": 1003.3}
- Ladder outcomes: {"PARTIAL_EXIT": 87, "SL_HIT": 34, "TIME_EXIT": 69}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 190 | 72.1 | +10.47 | +8.88 | 10.66 / 9.86 | +1989.8 |
| price ladder (+4.5/10/18%) | 190 | 82.6 | +5.28 | +6.15 | 9.26 / 8.37 | +1003.3 |
| time books on actual path | 190 | 79.5 | +6.58 | +6.54 | 10.17 / 9.21 | +1251.0 |
| time-ladder walk (SL→BE→trail) | 190 | 77.9 | +6.46 | +6.48 | 10.24 / 9.22 | +1228.1 |

- Book execution: walk survived to d3 **87.9%** · d5 **70.5%** · d15 **44.7%** · overlay avg books/trade **1.71**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 82, "SL_HIT": 23, "TIME_EXIT": 85}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 190 | 72.1 | +1.68 | 9.86 | +10.22 | -18.0 | 8.7 | 19.8 |
| gate+ratchet (as specified, no cap) | 190 | 76.3 | +1.30 | 10.14 | +7.11 | -9.0 | 9.2 | 23.0 |
| gate+ratchet + v6 15d cap | 190 | 76.3 | +1.29 | 10.04 | +7.03 | -9.0 | 8.7 | 19.8 |

- Gate split: **pass 71** · fail 96 · pre-gate stop 23
- Gate-fail sells at d3 close: n=96 avg +2.75% WR 80.2%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 58, "GATE_EXIT": 96, "SL_HIT": 36}

_Elapsed 251.1s · engine: zero-look-ahead Stage-3B walk-forward_