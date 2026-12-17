# Stage-3B Trade Horizon & TP-Ladder Analysis

- Generated: **2026-12-17 13:26 IST**
- Window: signals 2021-12-17 → 2026-12-16 (data 2021-08-19 → 2026-12-18)
- Universe: 2445 requested / 2445 fetched
- Horizons: [3, 5, 15, 30, 50] sessions after entry (close vs entry price)
- TP ladder: TP1 +4.5% book45→BE, TP2 +10.0% book30→trail TP1, TP3 +18.0% ride25 (cost 0.25% round trip)
- Time ladder: TP1 = close of session 3, TP2 = close of session 5, TP3 = close of session 15 (book 45/30/25)
- Gate rule: full quantity, day-3 close ≥ entry+1R keeps the position (else sell at that close); ratchet floors BE d4 → +1R d8 → +2R d14 → +3R d22 (max with swing stop, never down); no partials

## A: repo v5 (live rules: gap5-8 Mon/Wed, ₹100-2k, wait<=4, deep touch, risk 3-25%)

- **n = 280** (expected — → **OK**)
- Win rate **63.9%** | PF gross **6.52** / net **6.06** | avg **+8.51%** (+1.42R) | avg hold 10.5d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 279 | 1 | +3.90 | +3.89 | 72.4 | 46.2 | 15.8 | 2.2 | 4.75 / 4.28 | 0.66 | 44.1 |
| 5 | 279 | 1 | +5.37 | +5.73 | 74.9 | 56.6 | 23.3 | 6.8 | 5.75 / 5.28 | 0.88 | 45.9 |
| 15 | 279 | 1 | +9.64 | +7.84 | 74.6 | 59.1 | 44.4 | 25.4 | 6.81 / 6.44 | 1.65 | 35.1 |
| 30 | 275 | 5 | +9.26 | +7.39 | 70.5 | 58.5 | 45.5 | 27.3 | 4.5 / 4.31 | 1.64 | 46.9 |
| 50 | 272 | 8 | +13.39 | +11.79 | 72.4 | 64.3 | 52.6 | 36.0 | 6.07 / 5.85 | 2.33 | 54.8 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 76.1%** · **TP2 56.1%** · **TP3 30.0%**
- Actual (no TP): {"n": 279, "win_rate_pct": 63.8, "avg_pct": 8.47, "median_pct": 4.8, "pf_gross": 6.47, "pf_net": 6.01, "sum_pct": 2363.0}
- With TP ladder: {"n": 279, "win_rate_pct": 76.0, "avg_pct": 4.27, "median_pct": 6.15, "pf_gross": 4.92, "pf_net": 4.5, "sum_pct": 1190.8}
- Ladder outcomes: {"OPEN": 1, "PARTIAL_EXIT": 125, "SL_HIT": 67, "TIME_EXIT": 87}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 279 | 63.8 | +8.47 | +4.80 | 6.47 / 6.01 | +2363.0 |
| price ladder (+4.5/10/18%) | 279 | 76.0 | +4.27 | +6.15 | 4.92 / 4.5 | +1190.8 |
| time books on actual path | 279 | 71.7 | +5.39 | +5.26 | 5.91 / 5.39 | +1503.6 |
| time-ladder walk (SL→BE→trail) | 279 | 70.3 | +5.26 | +4.81 | 5.86 / 5.33 | +1468.8 |

- Book execution: walk survived to d3 **83.5%** · d5 **62.4%** · d15 **37.6%** · overlay avg books/trade **1.6**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 128, "SL_HIT": 46, "TIME_EXIT": 105}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 279 | 63.8 | +1.41 | 6.01 | +8.22 | -33.2 | 10.4 | 19.8 |
| gate+ratchet (as specified, no cap) | 279 | 68.5 | +1.05 | 5.98 | +5.66 | -20.5 | 9.5 | 23.0 |
| gate+ratchet + v6 15d cap | 279 | 68.5 | +1.05 | 5.96 | +5.64 | -20.5 | 9.0 | 19.8 |

- Gate split: **pass 97** · fail 136 · pre-gate stop 46
- Gate-fail sells at d3 close: n=136 avg +2.18% WR 73.5%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 87, "GATE_EXIT": 136, "SL_HIT": 56}

### MFE-capture grid (chandelier × floors × cap, gate off)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | capture% | kept10% |
|---|---|------|-------|--------|----------|---------|----------|---------|
| **actual (v6 baseline)** | 279 | 63.8 | +1.41 | 6.01 | +8.22 | -33.2 | 51.3 | 66.7 |
| chand=0R floors=none cap=15 | 279 | 63.8 | +1.41 | 6.01 | +8.22 | -33.2 | 51.3 | 66.7 |
| chand=0R floors=be cap=15 | 279 | 55.6 | +1.38 | 7.11 | +7.99 | -28.6 | 52.8 | 68.8 |
| chand=0R floors=none cap=none | 279 | 63.4 | +1.33 | 5.69 | +7.72 | -29.5 | 42.0 | 59.4 |
| chand=0R floors=be1 cap=15 | 279 | 57.7 | +1.31 | 7.07 | +7.62 | -23.8 | 52.9 | 64.4 |
| chand=0R floors=be cap=none | 279 | 55.6 | +1.31 | 6.78 | +7.56 | -24.8 | 43.5 | 62.6 |
| chand=0R floors=tiers cap=15 | 279 | 57.7 | +1.30 | 7.0 | +7.54 | -24.1 | 52.4 | 62.4 |
| chand=0R floors=be1 cap=none | 279 | 57.7 | +1.28 | 6.92 | +7.43 | -20.0 | 45.4 | 61.7 |
| chand=0R floors=tiers cap=none | 279 | 57.7 | +1.27 | 6.88 | +7.38 | -24.1 | 46.3 | 62.4 |
| chand=2R floors=none cap=15 | 279 | 65.2 | +1.21 | 5.72 | +7.37 | -24.1 | 49.1 | 63.3 |
| chand=2R floors=none cap=none | 279 | 64.9 | +1.22 | 5.63 | +7.26 | -22.8 | 43.7 | 57.1 |

_capture% = Σexit / ΣMFE (share of favorable excursion booked); kept10% = trades with MFE ≥10% that finished ≥+10%. All 36 combos in the JSON._

## B: loose pre-validation (wait<=10, any DOW/price, no risk band, EMA9-only touches)

- **n = 3381** (expected 3375 → **OK**)
- Win rate **29.3%** | PF gross **1.21** / net **1.12** | avg **+0.63%** (+0.14R) | avg hold 7.0d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 3376 | 5 | +0.57 | -0.16 | 47.9 | 20.8 | 7.4 | 1.3 | 1.28 / 1.15 | 0.12 | 63.4 |
| 5 | 3369 | 12 | +0.75 | -0.36 | 47.4 | 24.6 | 10.8 | 3.6 | 1.3 / 1.19 | 0.13 | 59.6 |
| 15 | 3338 | 43 | +2.14 | +0.11 | 50.6 | 35.5 | 22.7 | 10.6 | 1.57 / 1.49 | 0.45 | 45.4 |
| 30 | 3266 | 115 | +2.79 | +0.30 | 50.8 | 39.1 | 27.4 | 16.1 | 1.54 / 1.48 | 0.56 | 49.2 |
| 50 | 3223 | 158 | +5.76 | +1.56 | 53.6 | 43.9 | 34.5 | 23.1 | 2.04 / 1.97 | 1.29 | 52.5 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 51.6%** · **TP2 25.3%** · **TP3 11.6%**
- Actual (no TP): {"n": 3369, "win_rate_pct": 29.3, "avg_pct": 0.62, "median_pct": -2.44, "pf_gross": 1.21, "pf_net": 1.12, "sum_pct": 2096.3}
- With TP ladder: {"n": 3369, "win_rate_pct": 50.5, "avg_pct": 0.38, "median_pct": 0.43, "pf_gross": 1.18, "pf_net": 1.06, "sum_pct": 1284.9}
- Ladder outcomes: {"OPEN": 11, "PARTIAL_EXIT": 1420, "SL_HIT": 1623, "TIME_EXIT": 327}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 3369 | 29.3 | +0.62 | -2.44 | 1.21 / 1.12 | +2096.3 |
| price ladder (+4.5/10/18%) | 3369 | 50.5 | +0.38 | +0.43 | 1.18 / 1.06 | +1284.9 |
| time books on actual path | 3369 | 39.7 | +0.41 | -1.47 | 1.18 / 1.06 | +1369.0 |
| time-ladder walk (SL→BE→trail) | 3369 | 41.5 | +0.45 | -0.99 | 1.21 / 1.09 | +1510.9 |

- Book execution: walk survived to d3 **65.6%** · d5 **27.5%** · d15 **10.7%** · overlay avg books/trade **1.16**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 1848, "SL_HIT": 1159, "TIME_EXIT": 362}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 3369 | 29.3 | +0.14 | 1.12 | +0.37 | -383.0 | 17.8 | 30.7 |
| gate+ratchet (as specified, no cap) | 3368 | 39.4 | +0.11 | 1.1 | +0.23 | -212.2 | 22.6 | 40.0 |
| gate+ratchet + v6 15d cap | 3369 | 39.4 | +0.11 | 1.11 | +0.24 | -189.5 | 17.4 | 30.7 |

- Gate split: **pass 541** · fail 1669 · pre-gate stop 1159
- Gate-fail sells at d3 close: n=1669 avg +0.47% WR 53.7%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 858, "GATE_EXIT": 1669, "SL_HIT": 841}

## C: mid (gap5-8 Mon/Wed, ₹100-2k, wait<=4, NO deep-touch, NO risk cap)

- **n = 384** (expected 337 → **DELTA +47 vs PDF 337**)
- Win rate **56.2%** | PF gross **4.16** / net **3.89** | avg **+6.58%** (+1.15R) | avg hold 10.0d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 382 | 2 | +3.07 | +3.25 | 67.0 | 41.6 | 13.1 | 1.6 | 3.34 / 3.02 | 0.54 | 47.1 |
| 5 | 382 | 2 | +4.18 | +4.45 | 69.1 | 49.7 | 20.2 | 5.5 | 3.66 / 3.38 | 0.7 | 48.7 |
| 15 | 382 | 2 | +8.15 | +6.89 | 70.4 | 55.8 | 40.6 | 21.7 | 4.99 / 4.73 | 1.46 | 39.3 |
| 30 | 376 | 8 | +7.60 | +6.01 | 65.4 | 54.3 | 41.8 | 24.7 | 3.36 / 3.22 | 1.38 | 47.6 |
| 50 | 372 | 12 | +12.00 | +9.67 | 69.6 | 59.9 | 49.2 | 33.3 | 4.9 / 4.72 | 2.15 | 55.4 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 71.9%** · **TP2 48.4%** · **TP3 25.0%**
- Actual (no TP): {"n": 382, "win_rate_pct": 56.3, "avg_pct": 6.56, "median_pct": 1.89, "pf_gross": 4.14, "pf_net": 3.87, "sum_pct": 2505.0}
- With TP ladder: {"n": 382, "win_rate_pct": 71.7, "avg_pct": 3.33, "median_pct": 3.0, "pf_gross": 3.41, "pf_net": 3.12, "sum_pct": 1272.2}
- Ladder outcomes: {"OPEN": 2, "PARTIAL_EXIT": 173, "SL_HIT": 107, "TIME_EXIT": 102}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 382 | 56.3 | +6.56 | +1.89 | 4.14 / 3.87 | +2505.0 |
| price ladder (+4.5/10/18%) | 382 | 71.7 | +3.33 | +3.00 | 3.41 / 3.12 | +1272.2 |
| time books on actual path | 382 | 64.7 | +4.17 | +3.50 | 3.92 / 3.58 | +1592.9 |
| time-ladder walk (SL→BE→trail) | 382 | 64.4 | +4.12 | +3.23 | 4.11 / 3.73 | +1573.1 |

- Book execution: walk survived to d3 **81.4%** · d5 **54.5%** · d15 **32.2%** · overlay avg books/trade **1.54**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 188, "SL_HIT": 71, "TIME_EXIT": 123}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 382 | 56.3 | +1.15 | 3.87 | +6.31 | -51.1 | 11.0 | 19.8 |
| gate+ratchet (as specified, no cap) | 382 | 62.0 | +0.84 | 4.1 | +4.37 | -27.3 | 10.0 | 23.0 |
| gate+ratchet + v6 15d cap | 382 | 62.0 | +0.86 | 4.15 | +4.45 | -27.2 | 9.6 | 19.8 |

- Gate split: **pass 122** · fail 189 · pre-gate stop 71
- Gate-fail sells at d3 close: n=189 avg +1.59% WR 66.1%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 99, "GATE_EXIT": 189, "SL_HIT": 94}

## D: A minus deep-touch (EMA9-only touches allowed; risk 3-25% kept)

- **n = 383** (expected — → **OK**)
- Win rate **56.4%** | PF gross **4.31** / net **4.02** | avg **+6.67%** (+1.15R) | avg hold 10.0d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 381 | 2 | +3.15 | +3.33 | 67.2 | 41.7 | 13.1 | 1.6 | 3.52 / 3.18 | 0.54 | 47.0 |
| 5 | 381 | 2 | +4.27 | +4.47 | 69.3 | 49.9 | 20.2 | 5.5 | 3.86 / 3.56 | 0.7 | 48.8 |
| 15 | 381 | 2 | +8.27 | +6.90 | 70.6 | 55.9 | 40.7 | 21.8 | 5.25 / 4.96 | 1.46 | 39.4 |
| 30 | 375 | 8 | +7.73 | +6.06 | 65.6 | 54.4 | 41.9 | 24.8 | 3.47 / 3.33 | 1.39 | 47.7 |
| 50 | 371 | 12 | +12.09 | +9.73 | 69.8 | 60.1 | 49.3 | 33.4 | 4.98 / 4.81 | 2.16 | 55.3 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 72.1%** · **TP2 48.6%** · **TP3 25.1%**
- Actual (no TP): {"n": 381, "win_rate_pct": 56.4, "avg_pct": 6.65, "median_pct": 1.93, "pf_gross": 4.28, "pf_net": 4.0, "sum_pct": 2531.9}
- With TP ladder: {"n": 381, "win_rate_pct": 71.9, "avg_pct": 3.41, "median_pct": 3.04, "pf_gross": 3.6, "pf_net": 3.28, "sum_pct": 1299.2}
- Ladder outcomes: {"OPEN": 2, "PARTIAL_EXIT": 173, "SL_HIT": 106, "TIME_EXIT": 102}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 381 | 56.4 | +6.65 | +1.93 | 4.28 / 4.0 | +2531.9 |
| price ladder (+4.5/10/18%) | 381 | 71.9 | +3.41 | +3.04 | 3.6 / 3.28 | +1299.2 |
| time books on actual path | 381 | 64.8 | +4.25 | +3.53 | 4.13 / 3.76 | +1619.8 |
| time-ladder walk (SL→BE→trail) | 381 | 64.6 | +4.20 | +3.24 | 4.34 / 3.93 | +1600.1 |

- Book execution: walk survived to d3 **81.6%** · d5 **54.6%** · d15 **32.3%** · overlay avg books/trade **1.55**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 188, "SL_HIT": 70, "TIME_EXIT": 123}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 381 | 56.4 | +1.15 | 4.0 | +6.40 | -51.0 | 11.0 | 19.8 |
| gate+ratchet (as specified, no cap) | 381 | 62.2 | +0.85 | 4.31 | +4.45 | -27.3 | 10.0 | 23.0 |
| gate+ratchet + v6 15d cap | 381 | 62.2 | +0.87 | 4.38 | +4.53 | -27.2 | 9.6 | 19.8 |

- Gate split: **pass 122** · fail 189 · pre-gate stop 70
- Gate-fail sells at d3 close: n=189 avg +1.59% WR 66.1%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 98, "GATE_EXIT": 189, "SL_HIT": 94}

## E: A minus risk cap (stops >25% allowed; deep touch kept)

- **n = 281** (expected — → **OK**)
- Win rate **63.7%** | PF gross **6.14** / net **5.72** | avg **+8.39%** (+1.41R) | avg hold 10.5d

### Fixed-horizon returns (close at entry+T vs entry)

| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |
|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|
| 3 | 280 | 1 | +3.79 | +3.87 | 72.1 | 46.1 | 15.7 | 2.1 | 4.36 / 3.95 | 0.65 | 44.3 |
| 5 | 280 | 1 | +5.24 | +5.71 | 74.6 | 56.4 | 23.2 | 6.8 | 5.22 / 4.82 | 0.87 | 45.7 |
| 15 | 280 | 1 | +9.47 | +7.81 | 74.3 | 58.9 | 44.3 | 25.4 | 6.3 / 5.97 | 1.64 | 35.0 |
| 30 | 276 | 5 | +9.09 | +7.37 | 70.3 | 58.3 | 45.3 | 27.2 | 4.26 / 4.09 | 1.62 | 46.7 |
| 50 | 273 | 8 | +13.26 | +11.53 | 72.2 | 64.1 | 52.4 | 35.9 | 5.9 / 5.69 | 2.32 | 54.9 |

### TP-ladder overlay vs actual no-TP exit

- TP touch rates: **TP1 75.8%** · **TP2 55.9%** · **TP3 29.9%**
- Actual (no TP): {"n": 280, "win_rate_pct": 63.6, "avg_pct": 8.34, "median_pct": 4.7, "pf_gross": 6.09, "pf_net": 5.68, "sum_pct": 2336.1}
- With TP ladder: {"n": 280, "win_rate_pct": 75.7, "avg_pct": 4.16, "median_pct": 6.15, "pf_gross": 4.52, "pf_net": 4.14, "sum_pct": 1163.8}
- Ladder outcomes: {"OPEN": 1, "PARTIAL_EXIT": 125, "SL_HIT": 68, "TIME_EXIT": 87}

### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)

| variant | n | win% | avg % | med % | PF gross/net | Σ % |
|---|---|------|-------|-------|--------------|-----|
| actual (engine, no TP) | 280 | 63.6 | +8.34 | +4.70 | 6.09 / 5.68 | +2336.1 |
| price ladder (+4.5/10/18%) | 280 | 75.7 | +4.16 | +6.15 | 4.52 / 4.14 | +1163.8 |
| time books on actual path | 280 | 71.4 | +5.27 | +5.21 | 5.44 / 4.98 | +1476.6 |
| time-ladder walk (SL→BE→trail) | 280 | 70.0 | +5.15 | +4.80 | 5.38 / 4.91 | +1441.8 |

- Book execution: walk survived to d3 **83.2%** · d5 **62.1%** · d15 **37.5%** · overlay avg books/trade **1.6**/3
- Time-walk outcomes: {"PARTIAL_EXIT": 128, "SL_HIT": 47, "TIME_EXIT": 105}

### Day-3 gate + ratchet trail (full quantity, no partials)

| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |
|---|---|------|-------|--------|----------|---------|-------------|-------|
| actual (v6 engine) | 280 | 63.6 | +1.41 | 5.68 | +8.09 | -33.2 | 10.4 | 19.8 |
| gate+ratchet (as specified, no cap) | 280 | 68.2 | +1.04 | 5.5 | +5.54 | -20.5 | 9.5 | 23.0 |
| gate+ratchet + v6 15d cap | 280 | 68.2 | +1.04 | 5.49 | +5.52 | -20.5 | 9.0 | 19.8 |

- Gate split: **pass 97** · fail 136 · pre-gate stop 47
- Gate-fail sells at d3 close: n=136 avg +2.18% WR 73.5%
- Rule (no cap) outcomes: {"EMA_BREAK_EXIT": 88, "GATE_EXIT": 136, "SL_HIT": 56}

_Elapsed 163.4s · engine: zero-look-ahead Stage-3B walk-forward_