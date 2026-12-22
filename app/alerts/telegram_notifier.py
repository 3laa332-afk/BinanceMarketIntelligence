from __future__ import annotations

from pathlib import Path
import httpx


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str, enabled: bool) -> None:
        self.token, self.chat_id, self.enabled = token, chat_id, enabled
        self.errors = 0

    async def send(self, text: str) -> bool:
        if not self.enabled:
            return False
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(
                    f"https://api.telegram.org/bot{self.token}/sendMessage",
                    json={"chat_id": self.chat_id, "text": text},
                )
                response.raise_for_status()
                return True
        except httpx.HTTPError:
            self.errors += 1
            return False

    async def publish_post(self, text: str, image_path: str | Path | None = None) -> bool:
        if not self.enabled:
            return False
        p = Path(image_path) if image_path else None
        if p and p.is_file():
            try:
                async with httpx.AsyncClient(timeout=20) as client:
                    d = {'chat_id': self.chat_id}
                    if len(text) <= 1024:
                        d['caption'] = text
                    r = await client.post(f'https://api.telegram.org/bot{self.token}/sendPhoto', data=d, files={'photo': (p.name, p.read_bytes(), 'image/png')})
                    r.raise_for_status()
                if len(text) > 1024:
                    return await self.send(text[:4096])
                return True
            except Exception:
                self.errors += 1
                return False
        return await self.send(text[:4096])
