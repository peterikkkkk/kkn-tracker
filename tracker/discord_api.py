"""Bicara dengan Discord lewat REST API resmi (bot token). Tidak perlu bot menyala 24 jam."""
from __future__ import annotations

import time
from urllib.parse import quote

import requests

API = "https://discord.com/api/v10"


class DiscordError(Exception):
    pass


class Discord:
    def __init__(self, token: str):
        self.s = requests.Session()
        self.s.headers.update({
            "Authorization": f"Bot {token}",
            "User-Agent": "DiscordBot (kkn-tracker, 1.0)",
        })

    def _req(self, method: str, path: str, ok404: bool = False, **kw):
        for attempt in range(6):
            try:
                r = self.s.request(method, API + path, timeout=30, **kw)
            except requests.RequestException as e:
                if attempt == 5:
                    raise DiscordError(f"{method} {path}: {e}") from e
                time.sleep(2 + attempt * 2)
                continue
            if r.status_code == 429:
                try:
                    wait = float(r.json().get("retry_after", 1))
                except ValueError:
                    wait = 2
                time.sleep(min(wait, 30) + 0.2)
                continue
            if r.status_code >= 500:
                time.sleep(2 + attempt * 2)
                continue
            if r.status_code == 404 and ok404:
                return None
            if r.status_code >= 400:
                raise DiscordError(f"{method} {path}: HTTP {r.status_code} {r.text[:200]}")
            if r.status_code == 204 or not r.content:
                return None
            return r.json()
        raise DiscordError(f"{method} {path}: gagal setelah beberapa kali coba")

    # --- baca ---
    def channel(self, channel_id: str) -> dict:
        return self._req("GET", f"/channels/{channel_id}")

    def messages_after(self, channel_id: str, after_id: int) -> list[dict]:
        out: list[dict] = []
        cur = int(after_id)
        while True:
            batch = self._req("GET", f"/channels/{channel_id}/messages",
                              params={"after": str(cur), "limit": 100}) or []
            if not batch:
                break
            batch.sort(key=lambda m: int(m["id"]))
            out.extend(batch)
            cur = int(batch[-1]["id"])
            if len(batch) < 100:
                break
        return out

    def user(self, user_id: str) -> dict | None:
        return self._req("GET", f"/users/{user_id}", ok404=True)

    def message(self, channel_id: str, message_id: str) -> dict | None:
        return self._req("GET", f"/channels/{channel_id}/messages/{message_id}", ok404=True)

    def download(self, url: str) -> bytes:
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        return r.content

    # --- tulis ---
    def send(self, channel_id: str, content: str, reply_to: str | None = None) -> str:
        body = {"content": content[:2000], "allowed_mentions": {"parse": [], "replied_user": False}}
        if reply_to:
            body["message_reference"] = {"message_id": str(reply_to), "fail_if_not_exists": False}
        msg = self._req("POST", f"/channels/{channel_id}/messages", json=body)
        return msg["id"]

    def react(self, channel_id: str, message_id: str, emoji: str) -> None:
        self._req("PUT", f"/channels/{channel_id}/messages/{message_id}/reactions/{quote(emoji)}/@me",
                  ok404=True)

    def unreact(self, channel_id: str, message_id: str, emoji: str) -> None:
        self._req("DELETE", f"/channels/{channel_id}/messages/{message_id}/reactions/{quote(emoji)}/@me",
                  ok404=True)
