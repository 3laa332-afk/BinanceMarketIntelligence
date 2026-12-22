# Stage 3.3 live test

No valid Telegram token or authorized user/chat IDs were supplied in the project environment. Therefore Telegram polling and interactive Telegram actions are correctly disabled, and no claim of a successful Telegram end-to-end live approval is made.

The official disabled-mode live gate verifies that the backend and Streamlit stay healthy, `polling_instance_count=0`, no token appears in logs, and stages 3.1/3.2 continue. A credentialed 20-minute gate remains conditional on the user supplying a bot token and both authorized IDs; it must exercise preview, evidence, facts, approval/idempotency, rejection, regeneration, preferred selection, defer, expired callback and safe unauthorized access.

## Disabled-mode live results

Official run: 2026-08-04 18:08:27Z–18:28:30Z (20 minutes 2 seconds), one backend and one Streamlit process.

| Minute | Messages | Queue | Storage queue | Memory MB | Pollers | Notifications |
|---:|---:|---:|---:|---:|---:|---:|
| 0 | 6,215 | 0 | 0 | 173.5 | 0 | 0 |
| 1 | 11,037 | 0 | 2 | 178.1 | 0 | 0 |
| 2 | 15,656 | 0 | 2 | 184.4 | 0 | 0 |
| 3 | 19,854 | 0 | 0 | 188.4 | 0 | 0 |
| 4 | 24,056 | 0 | 5 | 192.3 | 0 | 0 |
| 5 | 29,098 | 0 | 355 | 197.9 | 0 | 0 |
| 6 | 33,442 | 0 | 4 | 196.6 | 0 | 0 |
| 7 | 37,263 | 3 | 3 | 199.6 | 0 | 0 |
| 8 | 41,634 | 0 | 4 | 201.1 | 0 | 0 |
| 9 | 45,701 | 0 | 0 | 203.2 | 0 | 0 |
| 10 | 50,082 | 0 | 0 | 206.0 | 0 | 0 |
| 11 | 56,005 | 0 | 2 | 206.7 | 0 | 0 |
| 12 | 60,083 | 1 | 4 | 206.7 | 0 | 0 |
| 13 | 67,599 | 0 | 5 | 207.1 | 0 | 0 |
| 14 | 72,517 | 1 | 11 | 209.0 | 0 | 0 |
| 15 | 78,132 | 0 | 1 | 214.1 | 0 | 0 |
| 16 | 82,336 | 0 | 1 | 217.4 | 0 | 0 |
| 17 | 86,559 | 0 | 1 | 218.1 | 0 | 0 |
| 18 | 89,982 | 0 | 9 | 224.4 | 0 | 0 |
| 19 | 94,545 | 0 | 1 | 216.1 | 0 | 0 |
| 20 | 99,824 | 0 | 0 | 217.1 | 0 | 0 |

All 21 samples reported healthy API, live WebSocket, zero drops, reconnects, true gaps and storage errors. Storage high-watermark was 647/20,000 and transient queues drained. Writer scans advanced from 3 to 116 with no writer error. Telegram correctly reported disabled/not configured, zero pollers, notifications, failures, callbacks and unauthorized attempts. This proves failure isolation, not credentialed Telegram functionality.
