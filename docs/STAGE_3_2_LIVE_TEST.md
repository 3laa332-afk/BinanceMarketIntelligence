# Stage 3.2 live test

## Run

Official launcher, exactly one backend and one Streamlit process, 2026-08-04 17:30:58Z–17:51:05Z (20 minutes 7 seconds). Both API and Streamlit returned HTTP 200 throughout. Public Binance REST/WebSocket feeds were live.

| Minute | Messages | Queue | Storage queue | Storage HWM | Memory MB | Writer scan ms | Drafts |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 3,791 | 0 | 0 | 647 | 170.9 | 6.06 | 0 |
| 1 | 8,852 | 0 | 0 | 647 | 176.1 | 277.33 | 6 |
| 2 | 13,344 | 0 | 0 | 647 | 184.5 | 78.37 | 8 |
| 3 | 16,813 | 0 | 0 | 647 | 188.6 | 385.32 | 19 |
| 4 | 20,293 | 0 | 1 | 647 | 194.6 | 62.97 | 19 |
| 5 | 24,149 | 2 | 7 | 647 | 196.2 | 241.38 | 19 |
| 6 | 29,785 | 0 | 10 | 647 | 195.3 | 55.21 | 29 |
| 7 | 35,458 | 0 | 1 | 647 | 198.1 | 498.51 | 40 |
| 8 | 40,825 | 0 | 7 | 647 | 201.3 | 2,726.27 | 44 |
| 9 | 45,219 | 2 | 7 | 647 | 203.8 | 28.76 | 45 |
| 10 | 49,534 | 0 | 3 | 647 | 203.8 | 26.82 | 51 |
| 11 | 53,573 | 0 | 32 | 647 | 204.1 | 167.31 | 58 |
| 12 | 57,506 | 4 | 0 | 647 | 205.1 | 18.52 | 65 |
| 13 | 64,952 | 0 | 345 | 647 | 208.8 | 476.36 | 78 |
| 14 | 69,266 | 0 | 0 | 647 | 208.9 | 144.03 | 83 |
| 15 | 74,447 | 0 | 73 | 647 | 211.7 | 16.40 | 86 |
| 16 | 79,890 | 0 | 2 | 660 | 215.2 | 402.30 | 90 |
| 17 | 83,557 | 0 | 18 | 660 | 217.1 | 316.15 | 91 |
| 18 | 87,285 | 0 | 13 | 660 | 220.4 | 35.39 | 95 |
| 19 | 92,388 | 0 | 0 | 660 | 214.5 | 449.25 | 104 |
| 20 | 98,013 | 0 | 1 | 660 | 218.4 | 23.56 | 112 |

Every sample reported: healthy API, live WebSocket, zero dropped messages, zero reconnects, zero true order-book gaps, and zero SQLite/storage errors. Queue peaks were transient and drained; storage high-watermark was 660/20,000. Backend working set rose from 170.9 MB to 218.4 MB while live caches warmed; no monotonic queue growth occurred.

## Writer results and audit

112 drafts were accepted; 0 rejected, fact-check failures, compliance failures, stale-after-generation failures, or duplicate-text rejections. Generation latency observed at the sampled endpoints ranged up to 2,031.66 ms. Twenty newest live drafts were audited: each had three source facts, factual/compliance scores of 100, zero unregistered numbers, and zero trading language. Styles observed included ENGAGING and URGENT_BRIEF; facts remained registry-backed.

Example: a BTCUSDT futures `LEAD_LAG_SHIFT` ENGAGING draft used only registered price, open-interest, and funding values and ended with monitoring language, not a trade recommendation. BANKUSDT and ETHUSDT urgent variants followed the same provenance rule. No publish/Square/Telegram route exists in OpenAPI.
