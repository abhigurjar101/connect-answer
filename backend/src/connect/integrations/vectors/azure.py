"""Embeddings from an Azure OpenAI embeddings deployment in our own subscription.

Written against the published REST API (`POST {endpoint}/openai/deployments/{deployment}/
embeddings?api-version=...`, header `api-key`). Needs the owner's Azure OpenAI resource
with an embeddings deployment; never called in tests. Text is never logged.
"""

from __future__ import annotations

from collections.abc import Sequence
from urllib.parse import urlsplit

import httpx

from connect.integrations.ports import NotConnected, OutsideSystemError

BATCH = 64


class AzureOpenAiEmbedding:
    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str,
        deployment: str,
        api_version: str,
        dimensions: int = 1536,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        host = urlsplit(endpoint).netloc if endpoint else ""
        self._base = f"https://{host}" if host else ""
        self._key = api_key
        self._deployment = deployment
        self._version = api_version
        self._size = dimensions
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._base and self._key and self._deployment)

    @property
    def dimensions(self) -> int:
        return self._size

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not self.configured:
            raise NotConnected("embeddings are not set up")
        found: list[list[float]] = []
        url = f"{self._base}/openai/deployments/{self._deployment}/embeddings"
        with httpx.Client(timeout=30, transport=self._transport) as client:
            for start in range(0, len(texts), BATCH):
                chunk = [text[:8000] for text in texts[start : start + BATCH]]
                try:
                    response = client.post(
                        url,
                        params={"api-version": self._version},
                        headers={"api-key": self._key},
                        json={"input": chunk},
                    )
                except httpx.HTTPError as error:
                    raise OutsideSystemError("the embeddings service did not answer") from error
                if response.status_code != 200:
                    raise OutsideSystemError(
                        f"the embeddings service answered {response.status_code}"
                    )
                rows = sorted(response.json().get("data", []), key=lambda row: row["index"])
                found.extend([float(v) for v in row["embedding"]] for row in rows)
        return found
