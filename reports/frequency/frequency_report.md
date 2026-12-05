# Rebalance frequency (RESEARCH)

Stay on weekly rot_n3_lb12_1_none: the in-sample pick 2session rot_n10_lb120_none does not lead the current rule on both $2,000 out-of-sample Sharpe and return and on at least half of the month-start paths.

The combo with the best in-sample Sharpe at $100,000 and 1x costs is the pick. Recommend a change only when that pick also has a higher $2,000 out-of-sample Sharpe and return than weekly rot_n3_lb12_1_none, and beats that rule on at least half of the out-of-sample month-start hold-to-end paths.

Survivorship caveat. The universe is today's S&P 500 constituents plus the desk's current US watchlist. Names that left the index or were delisted before the constituent file was saved are absent. Results are biased upward. Prices are Yahoo split-adjusted daily closes (Close, not Adj Close), so dividends are not in the return.

Window 2021-01-04 to 2026-12-04. Out of sample starts 2024-07-23. Variants 36. Desk hash `2df03f83726ac139` was not changed.

## $2,000 out of sample, 1x costs

| Variant | Cadence | Return | CAGR | Max DD | Sharpe | Trades | Fees | Rebalances |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| rot_n3_lb60_none | 2week | 930.0% | 168.0% | 45.7% | 1.71 | 144 | 274.00 | 62 |
| rot_n3_lb60_none | monthly | 862.8% | 160.5% | 48.3% | 1.67 | 75 | 146.00 | 30 |
| rot_n3_lb12_1_none | weekly | 869.1% | 161.2% | 47.0% | 1.65 | 205 | 437.00 | 124 |
| rot_n3_lb12_1_none | 2week | 735.9% | 145.4% | 51.1% | 1.57 | 108 | 231.00 | 62 |
| rot_n3_lb12_1_none | monthly | 665.6% | 136.4% | 52.5% | 1.54 | 57 | 117.00 | 30 |
| rot_n3_lb60_none | weekly | 542.3% | 119.5% | 55.9% | 1.48 | 269 | 504.00 | 124 |
| rot_n5_lb120_none | monthly | 475.5% | 109.6% | 47.8% | 1.47 | 116 | 213.00 | 30 |
| rot_n3_lb120_none | 2session | 521.9% | 116.5% | 56.5% | 1.44 | 511 | 982.00 | 298 |
| rot_n3_lb120_none | monthly | 503.5% | 113.8% | 52.1% | 1.38 | 72 | 131.00 | 30 |
| rot_n3_lb120_none | weekly | 475.2% | 109.5% | 56.8% | 1.37 | 238 | 449.00 | 124 |
| rot_n5_lb120_none | 2week | 403.5% | 98.0% | 49.2% | 1.35 | 215 | 409.00 | 62 |
| rot_n3_lb120_none | 2week | 475.5% | 109.6% | 60.6% | 1.35 | 128 | 242.00 | 62 |
| rot_n3_lb60_none | 2session | 410.5% | 99.2% | 51.9% | 1.35 | 578 | 1082.00 | 298 |
| rot_n3_lb120_none | 3session | 437.4% | 103.6% | 57.8% | 1.34 | 356 | 689.00 | 199 |
| rot_n3_lb60_none | 3session | 366.1% | 91.7% | 54.4% | 1.29 | 412 | 768.00 | 199 |
| rot_n3_lb12_1_none | 2session | 351.9% | 89.2% | 53.7% | 1.23 | 484 | 971.00 | 298 |
| rot_n3_lb120_spy | 2session | 295.1% | 78.7% | 57.3% | 1.20 | 466 | 902.00 | 298 |
| rot_n3_lb12_1_none | session | 320.8% | 83.6% | 56.9% | 1.18 | 924 | 1842.00 | 596 |
| rot_n5_lb120_none | 3session | 270.2% | 73.9% | 50.3% | 1.17 | 610 | 1138.00 | 199 |
| rot_n3_lb12_1_none | 3session | 298.7% | 79.4% | 51.9% | 1.16 | 321 | 671.00 | 199 |
| rot_n5_lb120_none | weekly | 236.6% | 67.1% | 50.2% | 1.10 | 394 | 751.00 | 124 |
| rot_n3_lb120_spy | 2week | 247.2% | 69.3% | 55.5% | 1.09 | 125 | 229.00 | 62 |
| rot_n3_lb120_none | session | 242.1% | 68.2% | 60.6% | 1.09 | 989 | 1896.00 | 596 |
| rot_n3_lb120_spy | weekly | 225.4% | 64.7% | 51.2% | 1.07 | 223 | 415.00 | 124 |
| rot_n5_lb120_none | 2session | 194.6% | 57.9% | 49.7% | 1.03 | 855 | 1613.00 | 298 |
| rot_n3_lb120_spy | 3session | 195.4% | 58.1% | 55.7% | 1.01 | 330 | 636.00 | 199 |
| rot_n3_lb120_spy | monthly | 201.3% | 59.4% | 52.1% | 1.01 | 69 | 128.00 | 30 |
| rot_n3_lb120_spy | session | 164.8% | 50.9% | 59.7% | 0.95 | 899 | 1727.00 | 596 |
| rot_n3_lb60_none | session | 131.6% | 42.6% | 57.7% | 0.87 | 1072 | 2004.00 | 596 |
| rot_n5_lb120_none | session | -41.8% | -20.5% | 61.9% | -0.03 | 1555 | 2840.00 | 596 |

These five variants are the named set. The other variants in the 36-name grid are in the JSON `rows` list. Fees are the $1-per-fill overlay. Basis points are separate and stay on in the no-fee column of the next table. A faster cadence places more trades, so the overlay is a larger share of a small account.

## Chosen and current at every capital

| Book | Capital | Cost | Return | CAGR | Max DD | Sharpe | Trades | Fees |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| weekly rot_n3_lb12_1_none | 500 | 1x | 643.7% | 133.6% | 47.7% | 1.50 | 198 | 420.00 |
| weekly rot_n3_lb12_1_none | 500 | no_fee | 949.8% | 170.2% | 46.8% | 1.69 | 206 | 0.00 |
| weekly rot_n3_lb12_1_none | 1000 | 1x | 790.4% | 152.0% | 47.2% | 1.60 | 201 | 432.00 |
| weekly rot_n3_lb12_1_none | 1000 | no_fee | 949.9% | 170.2% | 46.8% | 1.69 | 206 | 0.00 |
| weekly rot_n3_lb12_1_none | 2000 | 1x | 869.1% | 161.2% | 47.0% | 1.65 | 205 | 437.00 |
| weekly rot_n3_lb12_1_none | 2000 | no_fee | 949.9% | 170.2% | 46.8% | 1.69 | 206 | 0.00 |
| weekly rot_n3_lb12_1_none | 5000 | 1x | 917.2% | 166.6% | 46.9% | 1.67 | 206 | 440.00 |
| weekly rot_n3_lb12_1_none | 5000 | no_fee | 949.9% | 170.2% | 46.8% | 1.69 | 206 | 0.00 |
| weekly rot_n3_lb12_1_none | 10000 | 1x | 933.5% | 168.4% | 46.8% | 1.68 | 206 | 440.00 |
| weekly rot_n3_lb12_1_none | 10000 | no_fee | 949.9% | 170.2% | 46.8% | 1.69 | 206 | 0.00 |
| weekly rot_n3_lb12_1_none | 25000 | 1x | 943.4% | 169.5% | 46.8% | 1.69 | 206 | 440.00 |
| weekly rot_n3_lb12_1_none | 25000 | no_fee | 949.9% | 170.2% | 46.8% | 1.69 | 206 | 0.00 |
| weekly rot_n3_lb12_1_none | 50000 | 1x | 946.6% | 169.8% | 46.8% | 1.69 | 206 | 440.00 |
| weekly rot_n3_lb12_1_none | 50000 | no_fee | 949.9% | 170.2% | 46.8% | 1.69 | 206 | 0.00 |
| weekly rot_n3_lb12_1_none | 100000 | 1x | 948.3% | 170.0% | 46.8% | 1.69 | 206 | 440.00 |
| weekly rot_n3_lb12_1_none | 100000 | no_fee | 949.9% | 170.2% | 46.8% | 1.69 | 206 | 0.00 |
| 2session rot_n10_lb120_none | 500 | 1x | -98.4% | -82.5% | 98.4% | -3.41 | 372 | 530.00 |
| 2session rot_n10_lb120_none | 500 | no_fee | 312.2% | 82.0% | 45.6% | 1.37 | 1706 | 0.00 |
| 2session rot_n10_lb120_none | 1000 | 1x | -99.3% | -87.4% | 99.3% | -3.42 | 807 | 1232.00 |
| 2session rot_n10_lb120_none | 1000 | no_fee | 312.2% | 82.0% | 45.6% | 1.37 | 1723 | 0.00 |
| 2session rot_n10_lb120_none | 2000 | 1x | -20.1% | -9.0% | 55.3% | 0.10 | 1608 | 2875.00 |
| 2session rot_n10_lb120_none | 2000 | no_fee | 312.4% | 82.0% | 45.6% | 1.37 | 1731 | 0.00 |
| 2session rot_n10_lb120_none | 5000 | 1x | 162.4% | 50.3% | 48.2% | 1.02 | 1696 | 3228.00 |
| 2session rot_n10_lb120_none | 5000 | no_fee | 312.5% | 82.0% | 45.6% | 1.37 | 1732 | 0.00 |
| 2session rot_n10_lb120_none | 10000 | 1x | 235.3% | 66.8% | 46.7% | 1.21 | 1714 | 3300.00 |
| 2session rot_n10_lb120_none | 10000 | no_fee | 312.5% | 82.0% | 45.6% | 1.37 | 1732 | 0.00 |
| 2session rot_n10_lb120_none | 25000 | 1x | 281.1% | 76.0% | 46.0% | 1.31 | 1725 | 3341.00 |
| 2session rot_n10_lb120_none | 25000 | no_fee | 312.5% | 82.0% | 45.6% | 1.37 | 1732 | 0.00 |
| 2session rot_n10_lb120_none | 50000 | 1x | 296.7% | 79.1% | 45.8% | 1.34 | 1728 | 3354.00 |
| 2session rot_n10_lb120_none | 50000 | no_fee | 312.5% | 82.0% | 45.6% | 1.37 | 1732 | 0.00 |
| 2session rot_n10_lb120_none | 100000 | 1x | 304.5% | 80.5% | 45.7% | 1.36 | 1731 | 3362.00 |
| 2session rot_n10_lb120_none | 100000 | no_fee | 312.5% | 82.0% | 45.6% | 1.37 | 1732 | 0.00 |

## Start dates

Each figure is across month-start paths in the out-of-sample window. Hold-to-end runs from that month to the sample end. Rolling 12-month windows stop a year later. Beat % is the share of paths with a higher return than weekly rot_n3_lb12_1_none on the same dates.

| Variant | Cadence | Capital | Hold median | Hold worst | Hold best | Hold worst DD | Hold beat % | 12m median | 12m worst | 12m best | 12m beat % |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| rot_n3_lb12_1_none | weekly | 500 | 131.8% | -37.6% | 758.1% | 54.6% | 0.0% | 169.6% | 48.9% | 269.3% | 0.0% |
| rot_n3_lb12_1_none | weekly | 1000 | 167.8% | -32.1% | 881.8% | 50.9% | 0.0% | 206.4% | 77.1% | 310.5% | 0.0% |
| rot_n3_lb12_1_none | weekly | 2000 | 187.0% | -30.8% | 948.2% | 48.9% | 0.0% | 225.1% | 90.2% | 333.2% | 0.0% |
| rot_n3_lb12_1_none | weekly | 5000 | 196.5% | -29.9% | 988.7% | 47.7% | 0.0% | 236.2% | 98.0% | 348.7% | 0.0% |
| rot_n3_lb12_1_none | weekly | 10000 | 199.6% | -29.6% | 1002.3% | 47.2% | 0.0% | 240.0% | 100.7% | 354.4% | 0.0% |
| rot_n3_lb12_1_none | weekly | 25000 | 201.4% | -29.4% | 1010.5% | 47.0% | 0.0% | 242.3% | 102.3% | 357.8% | 0.0% |
| rot_n3_lb12_1_none | weekly | 50000 | 202.0% | -29.4% | 1013.3% | 46.9% | 0.0% | 243.1% | 102.9% | 359.0% | 0.0% |
| rot_n3_lb12_1_none | weekly | 100000 | 202.3% | -29.3% | 1014.6% | 46.9% | 0.0% | 243.5% | 103.1% | 359.5% | 0.0% |
| rot_n10_lb120_none | 2session | 500 | -98.4% | -99.1% | -1.3% | 99.1% | 0.0% | -98.1% | -98.9% | -38.3% | 0.0% |
| rot_n10_lb120_none | 2session | 1000 | -43.7% | -99.6% | 1.2% | 99.6% | 0.0% | -48.8% | -87.6% | 99.7% | 0.0% |
| rot_n10_lb120_none | 2session | 2000 | -5.8% | -52.5% | 116.3% | 61.6% | 3.3% | 15.5% | -43.1% | 247.0% | 0.0% |
| rot_n10_lb120_none | 2session | 5000 | 89.2% | -38.9% | 236.6% | 51.5% | 10.0% | 75.1% | 4.6% | 358.7% | 6.2% |
| rot_n10_lb120_none | 2session | 10000 | 121.1% | -33.9% | 303.9% | 47.8% | 10.0% | 96.9% | 21.5% | 399.4% | 12.5% |
| rot_n10_lb120_none | 2session | 25000 | 143.7% | -30.6% | 349.0% | 46.2% | 20.0% | 110.5% | 31.6% | 424.4% | 12.5% |
| rot_n10_lb120_none | 2session | 50000 | 151.4% | -29.4% | 364.3% | 45.9% | 20.0% | 115.6% | 35.0% | 433.0% | 12.5% |
| rot_n10_lb120_none | 2session | 100000 | 155.3% | -28.9% | 372.0% | 45.8% | 20.0% | 118.3% | 36.7% | 437.2% | 12.5% |
| rot_n10_lb120_none | 2week | 500 | 17.5% | -52.2% | 248.2% | 57.4% | 13.3% | 38.1% | -39.6% | 250.6% | 6.2% |
| rot_n10_lb120_none | 2week | 1000 | 74.1% | -41.0% | 362.7% | 50.2% | 20.0% | 94.4% | 0.2% | 336.6% | 31.2% |
| rot_n10_lb120_none | 2week | 2000 | 133.6% | -34.3% | 460.3% | 47.4% | 26.7% | 126.4% | 21.4% | 384.2% | 43.8% |
| rot_n10_lb120_none | 2week | 5000 | 173.4% | -30.0% | 525.9% | 46.3% | 26.7% | 146.5% | 33.9% | 413.3% | 43.8% |
| rot_n10_lb120_none | 2week | 10000 | 184.2% | -28.5% | 548.2% | 45.9% | 33.3% | 153.5% | 38.2% | 423.3% | 43.8% |
| rot_n10_lb120_none | 2week | 25000 | 190.1% | -27.6% | 561.9% | 45.6% | 33.3% | 157.7% | 40.8% | 429.4% | 50.0% |
| rot_n10_lb120_none | 2week | 50000 | 192.0% | -27.3% | 566.5% | 45.6% | 33.3% | 159.2% | 41.7% | 431.4% | 50.0% |
| rot_n10_lb120_none | 2week | 100000 | 193.0% | -27.2% | 568.8% | 45.5% | 33.3% | 159.9% | 42.1% | 432.4% | 50.0% |
| rot_n5_lb120_none | monthly | 500 | 197.7% | -26.9% | 491.3% | 49.9% | 63.3% | 160.8% | 24.1% | 476.0% | 62.5% |
| rot_n5_lb120_none | monthly | 1000 | 216.0% | -22.6% | 533.4% | 48.7% | 60.0% | 175.8% | 36.3% | 505.1% | 56.2% |
| rot_n5_lb120_none | monthly | 2000 | 225.2% | -20.2% | 565.2% | 48.0% | 56.7% | 183.9% | 43.0% | 519.6% | 56.2% |
| rot_n5_lb120_none | monthly | 5000 | 230.7% | -18.7% | 584.3% | 47.7% | 53.3% | 188.6% | 47.0% | 528.3% | 56.2% |
| rot_n5_lb120_none | monthly | 10000 | 232.6% | -18.3% | 590.7% | 47.6% | 53.3% | 190.3% | 48.4% | 531.2% | 56.2% |
| rot_n5_lb120_none | monthly | 25000 | 233.7% | -18.0% | 594.5% | 47.5% | 53.3% | 191.2% | 49.2% | 532.9% | 50.0% |
| rot_n5_lb120_none | monthly | 50000 | 234.0% | -17.9% | 595.8% | 47.5% | 53.3% | 191.6% | 49.4% | 533.5% | 50.0% |
| rot_n5_lb120_none | monthly | 100000 | 234.2% | -17.8% | 596.4% | 47.5% | 53.3% | 191.7% | 49.6% | 533.8% | 50.0% |

## Intraday

Yahoo 1h bars, regular session, 2024-01-09T09:30 through 2026-12-04T15:30 (5072 SPY hours, 730 daily sessions). This is the free Yahoo window of about 730 days, not the 2021 study and not the walk-forward split. The signal is the daily rank using closes before that session, so hourly and 4-hour runs trade the same momentum score more often. Every 4 hours rebalances on the 09:30 and 13:30 New York bars and is still marked through the later hours. Daily and weekly rows use the daily cache on these same dates. no_fee keeps 5 bps on single names and 2 bps on ETFs and charges $0 per fill. Prices are Yahoo Close, not Adj Close, so dividends are not in the return. These bars are not from Alpaca.

No hourly file for: GEV, RDDT, SOLV, NBIS, ALAB. Yahoo's 1h download returned no bars for each of these symbols. The error was: 1h data not available for the requested start and end. The requested range must be within the last 730 days.

Returns below are 1x costs ($1 per fill). Sharpe for the hourly and 4-hour books uses the last mark of each calendar day, annualised with 252 sessions, so it sits next to the daily and weekly Sharpe. no-fee is $0 per fill with the same basis points.

| Variant | Cadence | $500 | $1,000 | $2,000 | $5,000 | $10,000 | $25,000 | $50,000 | $100,000 | $2k no-fee | Trades @ $2k | Fees @ $2k |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| rot_n3_lb12_1_none | hourly | -99.6% | -99.7% | -99.9% | 154.7% | 694.7% | 1057.6% | 1182.1% | 1245.0% | 1308.1% | 2354 | 3781.00 |
| rot_n3_lb12_1_none | 4hour | -99.7% | -85.9% | 446.5% | 931.9% | 1109.3% | 1218.5% | 1255.0% | 1273.4% | 1291.8% | 2069 | 4116.00 |
| rot_n3_lb12_1_none | daily | -84.8% | 359.4% | 740.2% | 988.6% | 1075.3% | 1127.8% | 1145.3% | 1154.1% | 1163.0% | 1134 | 2277.00 |
| rot_n3_lb12_1_none | weekly | 926.9% | 1184.5% | 1321.3% | 1403.6% | 1431.5% | 1448.2% | 1453.8% | 1456.6% | 1459.4% | 256 | 530.00 |
| rot_n3_lb120_none | hourly | -99.7% | -99.9% | -99.9% | -34.2% | 789.9% | 1415.6% | 1634.7% | 1746.1% | 1858.0% | 1760 | 2838.00 |
| rot_n3_lb120_none | 4hour | -99.7% | -99.8% | 394.5% | 1243.6% | 1561.7% | 1758.9% | 1825.3% | 1858.6% | 1891.9% | 1990 | 3880.00 |
| rot_n3_lb120_none | daily | -99.2% | -35.0% | 408.2% | 739.6% | 855.7% | 926.3% | 950.1% | 962.0% | 973.8% | 1211 | 2322.00 |
| rot_n3_lb120_none | weekly | 264.2% | 513.6% | 648.7% | 732.4% | 760.8% | 778.0% | 783.7% | 786.6% | 789.5% | 290 | 547.00 |
| rot_n3_lb60_none | hourly | -100.0% | -99.9% | -99.9% | -100.0% | 192.6% | 485.6% | 588.5% | 640.6% | 693.1% | 1526 | 2534.00 |
| rot_n3_lb60_none | 4hour | -99.7% | -99.9% | -5.4% | 395.1% | 548.4% | 642.9% | 674.7% | 690.8% | 706.8% | 2021 | 3860.00 |
| rot_n3_lb60_none | daily | -100.0% | -99.7% | 200.6% | 460.4% | 551.5% | 607.1% | 625.7% | 635.0% | 644.4% | 1299 | 2454.00 |
| rot_n3_lb60_none | weekly | 247.9% | 503.8% | 640.4% | 723.4% | 751.4% | 768.3% | 773.9% | 776.7% | 779.6% | 330 | 613.00 |
| rot_n3_lb120_spy | hourly | -99.7% | -99.9% | -100.0% | 14.9% | 592.4% | 1007.1% | 1151.9% | 1225.3% | 1299.1% | 1757 | 2847.00 |
| rot_n3_lb120_spy | 4hour | -99.7% | -100.0% | 316.1% | 893.2% | 1103.7% | 1234.4% | 1278.3% | 1300.3% | 1322.3% | 1819 | 3570.00 |
| rot_n3_lb120_spy | daily | -99.9% | -27.8% | 284.9% | 510.1% | 588.5% | 636.3% | 652.3% | 660.3% | 668.3% | 1119 | 2149.00 |
| rot_n3_lb120_spy | weekly | 112.2% | 250.4% | 322.6% | 368.1% | 383.4% | 392.6% | 395.7% | 397.3% | 398.8% | 275 | 513.00 |
| rot_n5_lb120_none | hourly | -99.4% | -99.9% | -99.9% | -100.0% | -57.9% | 420.3% | 607.2% | 702.6% | 800.0% | 1635 | 2438.00 |
| rot_n5_lb120_none | 4hour | -99.5% | -99.8% | -99.9% | 261.4% | 523.3% | 691.4% | 748.6% | 777.4% | 806.3% | 1756 | 2953.00 |
| rot_n5_lb120_none | daily | -99.6% | -99.5% | -37.7% | 259.4% | 376.4% | 449.1% | 473.7% | 486.0% | 498.3% | 1917 | 3521.00 |
| rot_n5_lb120_none | weekly | 1.3% | 236.7% | 380.2% | 469.2% | 500.0% | 518.7% | 524.9% | 528.0% | 531.2% | 483 | 912.00 |

Research, not advice. No order is sent. The configured rule was not changed.
