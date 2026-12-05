# Long horizon (RESEARCH)

Stay on weekly rot_n3_lb12_1_none: it has the highest value-weight industry total return on the 100-year industry span (1,974,696,167.7%, CAGR 18.3%).

On the value-weight industry grid, take the highest total return on the longest span (the 100-year window, or the full file when that window starts before the data). Recommend that lookback, regime, and cadence for the stock rule only when it also beats weekly rot_n3_lb12_1_none on total return over the 50-year industry span. Otherwise stay. Single-name results are shown beside the 2- to 25-year industry spans and do not outvote them.

Industries are the Ken French 49 daily portfolios, value-weight in the headline and equal-weight beside it. Membership is set each June. The book holds the top 3 industries by trailing daily return: 12-1 (252 sessions, skip 21), 120 sessions, or 60 sessions, with no regime filter or a 200-session market filter. The filter uses the CRSP market (Mkt-RF+RF), because SPY does not exist in 1926. Rebalance cadences are daily, every 2 sessions, every 3 sessions, weekly, every 2 weeks, and monthly. Industry switches are charged 5 basis points. There is no per-fill dollar fee, so the percentage does not depend on account size. The market benchmark is gross Mkt-RF+RF and has no trading cost. French industry returns include dividends. The single-name results do not. Equal-weight industries and the single-name spans do not choose the rule.

Desk hash `2df03f83726ac139` was not changed.

## Names and industries

Each US name is mapped with its SEC SIC code and the Ken French 49 SIC ranges. The current picks are the liquid top 3 by the 12-1 rank on 2026-12-04. config/momo_holdings.json has an empty holdings list, so there is no broker book. Sandisk, when it appears, is SIC 3572 and falls in Computers (Hardw), not Electronic Equipment (Chips). IREN's filed SIC 6199 falls in Banking. MP Materials' SIC 1000 falls in Precious Metals. Non-US watchlist names are not in the US industry portfolios.

| Symbol | Where | SIC | French industry | French label |
| --- | --- | ---: | --- | --- |
| MRNA | current pick | 2836 | Drugs | Pharmaceutical Products |
| SNDK | current pick | 3572 | Hardw | Computers |
| AAOI | watchlist | 3674 | Chips | Electronic Equipment |
| ALAB | watchlist | 3674 | Chips | Electronic Equipment |
| AMD | watchlist | 3674 | Chips | Electronic Equipment |
| AME | watchlist | 3823 | LabEq | Measuring and Control Equipment |
| ANET | watchlist | 3576 | Hardw | Computers |
| APLD | watchlist | 7374 | BusSv | Business Services |
| AVGO | watchlist | 3674 | Chips | Electronic Equipment |
| COHR | watchlist | 3827 | LabEq | Measuring and Control Equipment |
| CRDO | watchlist | 3674 | Chips | Electronic Equipment |
| CRWV | watchlist | 7372 | Softw | Computer Software |
| IREN | watchlist | 6199 | Banks | Banking |
| LITE | watchlist | 3669 | Chips | Electronic Equipment |
| MP | watchlist | 1000 | Gold | Precious Metals |
| MRVL | watchlist | 3674 | Chips | Electronic Equipment |
| NBIS | watchlist | 7370 | Softw | Computer Software |
| NVDA | watchlist | 3674 | Chips | Electronic Equipment |
| TSM | watchlist | 3674 | Chips | Electronic Equipment |
| VRT | watchlist | 3679 | Chips | Electronic Equipment |
| MU | watchlist and current pick | 3674 | Chips | Electronic Equipment |
| 02050 | watchlist, not a US listing | None | not in the French US file |  |
| 6324 | watchlist, not a US listing | None | not in the French US file |  |
| 6471 | watchlist, not a US listing | None | not in the French US file |  |
| 6594 | watchlist, not a US listing | None | not in the French US file |  |
| LYC | watchlist, not a US listing | None | not in the French US file |  |
| SHA0 | watchlist, not a US listing | None | not in the French US file |  |

Weekly 12-1 value-weight industry book at the last rebalance (2026-09-28): Hardw, Mach, Mines.

## 2 years, industries, value-weight

2024-09-30 to 2026-09-30. Sessions 502.

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| ind_n3_lb60_spy | 2-week | 54.2% | 24.2% | 22.4% |
| ind_n3_lb12_1_none | monthly | 43.1% | 19.6% | 21.3% |
| ind_n3_lb120_none | 2-week | 41.9% | 19.1% | 27.3% |
| ind_n3_lb60_spy | 3-session | 41.8% | 19.1% | 20.3% |
| ind_n3_lb60_none | 2-week | 40.9% | 18.7% | 22.7% |
| ind_n3_lb120_spy | 2-week | 38.6% | 17.7% | 32.1% |
| ind_n3_lb120_spy | 2-session | 37.5% | 17.3% | 32.3% |
| ind_n3_lb120_none | weekly | 37.5% | 17.3% | 27.7% |
| ind_n3_lb12_1_none | weekly | 24.8% | 11.7% | 26.4% |
| market Mkt-RF+RF | buy and hold | 37.4% | 17.2% | 19.6% |

### 2 years, equal-weight, same two books

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| ind_n3_lb12_1_none | weekly | 68.6% | 29.9% | 18.7% |
| ind_n3_lb60_spy | 2-week | 32.7% | 15.2% | 29.4% |

## 5 years, industries, value-weight

2021-09-30 to 2026-09-30. Sessions 1255.

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| ind_n3_lb12_1_none | weekly | 153.4% | 20.4% | 27.0% |
| ind_n3_lb12_1_none | monthly | 139.6% | 19.1% | 26.4% |
| ind_n3_lb12_1_none | 2-week | 129.0% | 18.0% | 31.1% |
| ind_n3_lb12_1_none | 3-session | 128.0% | 17.9% | 30.0% |
| ind_n3_lb12_1_none | 2-session | 103.6% | 15.3% | 28.8% |
| ind_n3_lb12_1_none | daily | 101.1% | 15.0% | 28.1% |
| ind_n3_lb60_spy | 2-week | 67.3% | 10.8% | 32.4% |
| ind_n3_lb60_none | monthly | 66.0% | 10.7% | 30.0% |
| market Mkt-RF+RF | buy and hold | 80.1% | 12.5% | 25.6% |

### 5 years, equal-weight, same two books

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| ind_n3_lb12_1_none | weekly | 206.3% | 25.1% | 21.3% |

## 10 years, industries, value-weight

2016-09-30 to 2026-09-30. Sessions 2513.

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| ind_n3_lb12_1_none | weekly | 582.7% | 21.2% | 33.9% |
| ind_n3_lb12_1_none | monthly | 476.5% | 19.1% | 30.1% |
| ind_n3_lb120_none | 2-week | 468.0% | 19.0% | 37.5% |
| ind_n3_lb12_1_none | 3-session | 443.8% | 18.5% | 36.0% |
| ind_n3_lb12_1_none | 2-session | 414.7% | 17.8% | 37.8% |
| ind_n3_lb12_1_none | 2-week | 398.7% | 17.4% | 38.7% |
| ind_n3_lb12_1_none | daily | 393.4% | 17.3% | 37.1% |
| ind_n3_lb120_spy | 3-session | 369.6% | 16.7% | 37.1% |
| market Mkt-RF+RF | buy and hold | 314.6% | 15.3% | 34.2% |

### 10 years, equal-weight, same two books

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| ind_n3_lb12_1_none | weekly | 584.0% | 21.2% | 43.9% |

## 25 years, industries, value-weight

2001-10-01 to 2026-09-30. Sessions 6290.

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| ind_n3_lb12_1_none | weekly | 4,698.5% | 16.7% | 70.6% |
| ind_n3_lb12_1_none | 2-week | 4,685.3% | 16.7% | 66.2% |
| ind_n3_lb12_1_none | monthly | 4,392.1% | 16.4% | 65.6% |
| ind_n3_lb12_1_none | 2-session | 3,767.3% | 15.7% | 71.9% |
| ind_n3_lb12_1_none | 3-session | 3,729.2% | 15.7% | 70.7% |
| ind_n3_lb12_1_none | daily | 3,354.9% | 15.2% | 70.1% |
| ind_n3_lb120_spy | 2-session | 3,280.4% | 15.1% | 51.8% |
| ind_n3_lb60_spy | monthly | 3,046.6% | 14.8% | 52.7% |
| market Mkt-RF+RF | buy and hold | 1,178.0% | 10.7% | 54.6% |

### 25 years, equal-weight, same two books

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| ind_n3_lb12_1_none | weekly | 5,068.3% | 17.1% | 56.7% |

## 50 years, industries, value-weight

1976-09-30 to 2026-09-30. Sessions 12603.

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| ind_n3_lb12_1_none | 3-session | 478,079.1% | 18.5% | 68.8% |
| ind_n3_lb12_1_none | monthly | 474,556.9% | 18.4% | 65.6% |
| ind_n3_lb12_1_none | weekly | 390,021.5% | 18.0% | 70.6% |
| ind_n3_lb12_1_none | 2-session | 374,811.2% | 17.9% | 69.8% |
| ind_n3_lb12_1_none | 2-week | 310,084.9% | 17.4% | 70.2% |
| ind_n3_lb12_1_none | daily | 222,408.2% | 16.7% | 70.1% |
| ind_n3_lb120_none | 3-session | 158,143.1% | 15.9% | 57.1% |
| ind_n3_lb12_1_spy | 3-session | 147,789.9% | 15.7% | 57.2% |
| market Mkt-RF+RF | buy and hold | 29,318.5% | 12.0% | 54.6% |

### 50 years, equal-weight, same two books

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| ind_n3_lb12_1_none | 3-session | 57,539,290.2% | 30.4% | 66.7% |
| ind_n3_lb12_1_none | weekly | 81,959,846.9% | 31.3% | 70.8% |

## 100 years, industries, value-weight

1926-09-30 to 2026-09-30. Sessions 26264. The file starts 1926-07-01, which is before this window, so the span is 100 years and not every session in the file.

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| ind_n3_lb12_1_none | weekly | 1,974,696,167.7% | 18.3% | 80.4% |
| ind_n3_lb12_1_none | 2-week | 1,796,167,534.4% | 18.2% | 82.9% |
| ind_n3_lb12_1_none | 3-session | 994,051,294.3% | 17.5% | 85.1% |
| ind_n3_lb12_1_none | monthly | 809,271,356.2% | 17.2% | 78.5% |
| ind_n3_lb12_1_none | 2-session | 592,302,347.0% | 16.9% | 80.7% |
| ind_n3_lb12_1_none | daily | 505,073,682.3% | 16.7% | 80.2% |
| ind_n3_lb12_1_spy | 2-week | 236,133,314.5% | 15.8% | 83.7% |
| ind_n3_lb12_1_spy | weekly | 222,565,721.5% | 15.7% | 83.8% |
| market Mkt-RF+RF | buy and hold | 1,688,706.5% | 10.2% | 84.1% |

### 100 years, equal-weight, same two books

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| ind_n3_lb12_1_none | weekly | 1,279,390,984,164,856.5% | 35.2% | 70.8% |

## 2 years, single names

2024-12-04 to 2026-12-04. Sessions 502. Names with a price on the first session: 504 of 512. Today's S&P 500 plus the desk US watchlist. Dividends are not in these returns.

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| rot_n3_lb120_none | 2-session | 570.0% | 159.0% | 53.5% |
| rot_n3_lb120_none | weekly | 512.6% | 147.7% | 55.2% |
| rot_n3_lb60_none | 2-session | 507.1% | 146.5% | 44.8% |
| rot_n3_lb60_none | 3-session | 484.5% | 141.9% | 47.1% |
| rot_n3_lb60_none | 2-week | 437.9% | 132.1% | 52.6% |
| rot_n3_lb12_1_none | weekly | 430.6% | 130.5% | 46.8% |
| rot_n3_lb120_none | daily | 424.0% | 129.0% | 54.6% |
| rot_n3_lb120_none | 3-session | 404.7% | 124.8% | 58.9% |
| market Mkt-RF+RF | buy and hold | 28.4% | 14.7% | 19.6% |

Market window 2024-12-04 to 2026-09-30. The stock window ends on the last Yahoo session, which can be later.

## 5 years, single names

2021-12-06 to 2026-12-04. Sessions 1255. Names with a price on the first session: 494 of 512. Today's S&P 500 plus the desk US watchlist. Dividends are not in these returns.

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| rot_n3_lb12_1_none | weekly | 3,018.2% | 99.1% | 46.8% |
| rot_n5_lb120_none | monthly | 2,453.5% | 91.3% | 47.5% |
| rot_n3_lb12_1_none | monthly | 2,401.8% | 90.5% | 52.4% |
| rot_n3_lb12_1_none | daily | 2,157.8% | 86.7% | 55.4% |
| rot_n3_lb12_1_none | 2-session | 2,092.1% | 85.6% | 51.1% |
| rot_n3_lb120_none | 3-session | 2,017.5% | 84.3% | 58.9% |
| rot_n3_lb120_none | 2-session | 1,995.5% | 83.9% | 60.1% |
| rot_n3_lb120_none | daily | 1,868.3% | 81.6% | 54.6% |
| market Mkt-RF+RF | buy and hold | 75.6% | 12.4% | 25.4% |

Market window 2021-12-06 to 2026-09-30. The stock window ends on the last Yahoo session, which can be later.

## 10 years, single names

2016-12-05 to 2026-12-04. Sessions 2514. Names with a price on the first session: 469 of 512. Today's S&P 500 plus the desk US watchlist. Dividends are not in these returns.

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| rot_n3_lb12_1_none | weekly | 32,398.7% | 78.4% | 46.8% |
| rot_n3_lb12_1_none | 3-session | 22,926.2% | 72.3% | 54.0% |
| rot_n5_lb120_none | monthly | 17,651.5% | 67.9% | 47.5% |
| rot_n3_lb12_1_none | monthly | 16,899.7% | 67.2% | 52.4% |
| rot_n3_lb12_1_none | daily | 16,022.2% | 66.3% | 55.4% |
| rot_n3_lb12_1_none | 2-week | 16,002.9% | 66.3% | 51.1% |
| rot_n3_lb12_1_none | 2-session | 13,585.4% | 63.6% | 53.0% |
| rot_n3_lb120_none | 2-week | 10,257.3% | 59.1% | 60.8% |
| market Mkt-RF+RF | buy and hold | 301.5% | 15.2% | 34.2% |

Market window 2016-12-05 to 2026-09-30. The stock window ends on the last Yahoo session, which can be later.

## 25 years, single names

2001-12-04 to 2026-12-04. Sessions 6291. Names with a price on the first session: 364 of 512. Today's S&P 500 plus the desk US watchlist. Dividends are not in these returns.

| Variant | Cadence | Total return | CAGR | Max drawdown |
| --- | --- | ---: | ---: | ---: |
| rot_n3_lb12_1_none | monthly | 214,553.9% | 35.9% | 73.9% |
| rot_n3_lb120_none | weekly | 213,852.5% | 35.9% | 79.2% |
| rot_n5_lb120_none | monthly | 194,962.0% | 35.4% | 72.1% |
| rot_n3_lb12_1_none | weekly | 189,503.1% | 35.2% | 77.1% |
| rot_n3_lb12_1_none | 3-session | 154,798.5% | 34.2% | 75.1% |
| rot_n3_lb12_1_none | 2-week | 146,750.5% | 33.9% | 77.8% |
| rot_n3_lb12_1_none | 2-session | 137,089.9% | 33.5% | 78.0% |
| rot_n3_lb120_spy | weekly | 130,086.3% | 33.2% | 59.1% |
| market Mkt-RF+RF | buy and hold | 1,064.5% | 10.4% | 54.6% |

Market window 2001-12-04 to 2026-09-30. The stock window ends on the last Yahoo session, which can be later.

Research, not advice. No order is sent. The configured rule was not changed.
