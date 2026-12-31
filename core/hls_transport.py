"""Session and retry handling for the HLS worker."""
from __future__ import annotations

import asyncio
import logging

import aiohttp
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7

from .hls_playlist import HLSWorkerConfig

log = logging.getLogger(__name__)


class AES128Decryptor:
    def __init__(self) -> None:
        self._cache: dict[str, bytes] = {}

    async def get_key(
        self,
        session: aiohttp.ClientSession,
        key_url: str,
        timeout: aiohttp.ClientTimeout,
        retries: int,
        retry_base_delay_seconds: float,
        retry_max_delay_seconds: float,
    ) -> bytes:
        if key_url in self._cache:
            return self._cache[key_url]

        attempt = 0
        while True:
            attempt += 1
            try:
                async with session.get(key_url, timeout=timeout) as resp:
                    resp.raise_for_status()
                    key = await resp.read()
                if len(key) != 16:
                    raise ValueError(f"AES-128 key must be 16 bytes, got {len(key)}")
                self._cache[key_url] = key
                return key
            except Exception:
                if attempt >= retries:
                    raise
                delay = min(retry_max_delay_seconds, retry_base_delay_seconds * (2 ** (attempt - 1)))
                await asyncio.sleep(delay)

    @staticmethod
    def decrypt_aes128_cbc(ciphertext: bytes, key: bytes, iv: bytes) -> bytes:
        cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
        decryptor = cipher.decryptor()
        padded = decryptor.update(ciphertext) + decryptor.finalize()

        unpadder = PKCS7(algorithms.AES.block_size).unpadder()
        plaintext = unpadder.update(padded) + unpadder.finalize()
        return plaintext


class HLSTransport:
    def __init__(self, config: HLSWorkerConfig):
        self.config = config
        self._session: aiohttp.ClientSession | None = None
        self._decryptor = AES128Decryptor()

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "User-Agent": self.config.user_agent,
            "Accept": "*/*",
            "Connection": "keep-alive",
        }
        if self.config.referer:
            headers["Referer"] = self.config.referer
        if self.config.origin:
            headers["Origin"] = self.config.origin
        if self.config.authorization:
            headers["Authorization"] = self.config.authorization

        headers.update(self.config.headers)
        return headers

    def _build_timeout(self) -> aiohttp.ClientTimeout:
        return aiohttp.ClientTimeout(
            total=self.config.request_timeout_seconds,
            connect=min(10.0, self.config.request_timeout_seconds),
            sock_read=self.config.request_timeout_seconds,
            sock_connect=min(10.0, self.config.request_timeout_seconds),
        )

    async def _fetch_text(self, url: str) -> str:
        assert self._session is not None

        last_exc: Exception | None = None
        for attempt in range(1, self.config.max_retries + 1):
            try:
                async with self._session.get(url, timeout=self._build_timeout()) as resp:
                    resp.raise_for_status()
                    return await resp.text()
            except Exception as exc:
                last_exc = exc
                if attempt >= self.config.max_retries:
                    break
                delay = min(
                    self.config.retry_max_delay_seconds,
                    self.config.retry_base_delay_seconds * (2 ** (attempt - 1)),
                )
                log.warning(
                    "Fetch text failed (attempt %d/%d): %s",
                    attempt,
                    self.config.max_retries,
                    exc,
                )
                await asyncio.sleep(delay)

        raise RuntimeError(f"Failed fetching URL after retries: {url}") from last_exc

    async def _fetch_bytes(self, url: str) -> bytes:
        assert self._session is not None

        last_exc: Exception | None = None
        for attempt in range(1, self.config.max_retries + 1):
            try:
                async with self._session.get(url, timeout=self._build_timeout()) as resp:
                    resp.raise_for_status()
                    return await resp.read()
            except Exception as exc:
                last_exc = exc
                if attempt >= self.config.max_retries:
                    break
                delay = min(
                    self.config.retry_max_delay_seconds,
                    self.config.retry_base_delay_seconds * (2 ** (attempt - 1)),
                )
                log.warning(
                    "Fetch bytes failed (attempt %d/%d): %s",
                    attempt,
                    self.config.max_retries,
                    exc,
                )
                await asyncio.sleep(delay)

        raise RuntimeError(f"Failed fetching bytes after retries: {url}") from last_exc
