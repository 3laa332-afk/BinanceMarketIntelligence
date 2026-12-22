from __future__ import annotations

import asyncio

import httpx

from .formatter import split_message


class TelegramBot:
    def __init__(self, token: str):
        self._token = token
        self.offset = 0

    async def call(self, method, payload=None):
        async with httpx.AsyncClient(timeout=35) as client:
            response = await client.post(
                f"https://api.telegram.org/bot{self._token}/{method}", json=payload or {}
            )
            response.raise_for_status()
            data = response.json()
            if not data.get("ok"):
                raise httpx.HTTPError("telegram_api_rejected")
            return data["result"]

    async def send(self, chat_id, text, reply_markup=None):
        result = None
        for chunk in split_message(text):
            result = await self.call(
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": chunk,
                    "parse_mode": "HTML",
                    "reply_markup": reply_markup if chunk == split_message(text)[-1] else None,
                },
            )
            await asyncio.sleep(0)
        return result

    async def updates(self):
        result = await self.call(
            "getUpdates",
            {
                "offset": self.offset,
                "timeout": 25,
                "allowed_updates": ["message", "callback_query"],
            },
        )
        if result:
            self.offset = max(x["update_id"] for x in result) + 1
        return result

    async def answer(self, callback_id, text):
        return await self.call(
            "answerCallbackQuery",
            {"callback_query_id": callback_id, "text": text, "show_alert": False},
        )
