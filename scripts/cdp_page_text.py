from __future__ import annotations

import json
import re
import sys
from urllib.request import urlopen

from websockets.sync.client import connect


def main() -> None:
    port = int(sys.argv[1])
    with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=3) as response:
        pages = json.load(response)
    page = next(item for item in pages if item.get("type") == "page")
    request = {
        "id": 1,
        "method": "Runtime.evaluate",
        "params": {
            "expression": (
                "JSON.stringify({body: document.body.innerText, "
                "toggle: document.querySelector('input[type=\"checkbox\"]')"
                "?.parentElement?.parentElement?.outerHTML || ''})"
            ),
            "returnByValue": True,
        },
    }
    with connect(page["webSocketDebuggerUrl"], open_timeout=3) as websocket:
        websocket.send(json.dumps(request))
        while True:
            response = json.loads(websocket.recv(timeout=10))
            if response.get("id") == 1:
                payload = json.loads(response["result"]["result"].get("value", "{}"))
                body = payload.get("body", "")
                cycle = re.search(r"دورات تحديث الواجهة\s*(\d+)", body)
                requests = re.search(
                    r"طلبات API الفعلية في الجلسة:\s*(\d+)", body
                )
                ui_time = re.search(
                    r"آخر تحديث للواجهة\s*(\d{2}:\d{2}:\d{2} UTC)", body
                )
                print(
                    json.dumps(
                        {
                            "cycle": int(cycle.group(1)) if cycle else None,
                            "requests": int(requests.group(1)) if requests else None,
                            "ui_time": ui_time.group(1) if ui_time else None,
                            "has_symbol": "BTCUSDT" in body,
                            "has_live_status": "التحديث الحي" in body,
                            "toggle_html": payload.get("toggle", ""),
                        }
                    )
                )
                return


if __name__ == "__main__":
    main()
