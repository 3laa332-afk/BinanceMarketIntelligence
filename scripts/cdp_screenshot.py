from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from urllib.request import urlopen

from websockets.sync.client import connect


def main() -> None:
    port = int(sys.argv[1])
    output = Path(sys.argv[2])
    with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=3) as response:
        pages = json.load(response)
    page = next(item for item in pages if item.get("type") == "page")
    request = {
        "id": 1,
        "method": "Page.captureScreenshot",
        "params": {
            "format": "png",
            "captureBeyondViewport": False,
            "fromSurface": True,
        },
    }
    with connect(page["webSocketDebuggerUrl"], open_timeout=3) as websocket:
        websocket.send(json.dumps(request))
        while True:
            response = json.loads(websocket.recv(timeout=10))
            if response.get("id") == 1:
                output.write_bytes(base64.b64decode(response["result"]["data"]))
                print(output)
                return


if __name__ == "__main__":
    main()
