import time
from collections import defaultdict, deque


class AuthorizationGuard:
    def __init__(self, users, chats):
        self.users = set(users)
        self.chats = set(chats)

    def authorized(self, user_id: int, chat_id: int) -> bool:
        return user_id in self.users and chat_id in self.chats

    def check(self, user_id: int, chat_id: int, source: str) -> dict:
        reason = None
        if source not in {"telegram", "streamlit"}:
            reason = "unknown_reviewer_source"
        elif user_id not in self.users:
            reason = "reviewer_user_not_allowed"
        elif chat_id not in self.chats:
            reason = "reviewer_context_not_allowed"
        return {
            "reviewer_identity": {"user_id": user_id, "context_id": chat_id},
            "reviewer_source": source,
            "authorized": reason is None,
            "rejection_reason": reason,
        }


class SlidingWindowLimiter:
    def __init__(self):
        self._events = defaultdict(deque)

    def allow(self, key, limit: int, seconds: int = 60) -> bool:
        now = time.monotonic()
        bucket = self._events[key]
        while bucket and bucket[0] <= now - seconds:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        return True
