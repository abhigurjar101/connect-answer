# Groq API Reference for Connect Answer AI

> **Source:** Examined live from [Groq Supported Models](https://console.groq.com/docs/models), [Groq API Reference](https://console.groq.com/docs/api-reference), and [Groq Images & Vision](https://console.groq.com/docs/vision) (Dec 2026).
> **Base URL:** `https://api.groq.com/openai/v1`
> **Auth Header:** `Authorization: Bearer $CONNECT_GROQ_API_KEY` (stored in Azure Key Vault for `stage`/`prod`; never committed to git).

---

## 1. Model Catalog & Connect Answer Feature Mapping

### Production Models (Recommended for Live Workloads)

| Model ID | Modality | Speed / Limits (Dev Plan) | Context / Max Output | Connect Answer Use Case |
| :--- | :--- | :--- | :--- | :--- |
| `openai/gpt-oss-120b` | Text + Reasoning + Tools + JSON | ~500 t/s · 250K TPM · 1K RPM · $0.33/$0.71 per 1M | 131,072 / 65,536 | Primary LLM: Sam outreach, AI agents, intake extraction, orders, compliance, copilot Q&A, website concierge |
| `openai/gpt-oss-20b` | Text + Fast Reasoning + JSON | ~1000 t/s · 250K TPM · 1K RPM · $0.17/$0.36 per 1M | 131,072 / 65,536 | Low-latency classification, column mapping, quick drafts |
| `llama-3.3-70b-versatile` | Text + Tools + JSON | ~280 t/s · Enterprise | 131,072 / 32,768 | Enterprise alternative for text/outreach/concierge |
| `llama-3.1-8b-instant` | Text | ~560 t/s · Enterprise | 131,072 / 131,072 | Ultra-fast lightweight routing/triage |
| `whisper-large-v3-turbo` | Speech-to-Text (STT) | 400K ASH · 400 RPM · $0.04/hr · 100 MB max | — | Voice intake & call transcription (fast, low cost) |
| `whisper-large-v3` | Speech-to-Text (STT) | 200K ASH · 300 RPM · $0.111/hr · 100 MB max | — | High-accuracy medical/multilingual call transcription |

### Vision, Audio TTS & Safety Models (Preview / Specialized)

| Model ID | Modality | Limits | Context / Max Output | Connect Answer Use Case |
| :--- | :--- | :--- | :--- | :--- |
| `qwen/qwen3.8-27b` | **Vision + OCR + Text + Tools + JSON** | ~450 t/s · 250K TPM · 1K RPM · 20 MB/req · max 3 images/req | 131,072 / 16,384 | **Universal File Import Vision OCR** (scanned PDFs, faxes, insurance cards, images) |
| `meta-models/muse-spark-open` | **Vision + Reasoning** (Enterprise Preview) | ~350 t/s · max 5 images/req | 131,072 / 131,072 | High-complexity multi-page fax/document Vision OCR |
| `canopylabs/orpheus-v1-english` | Text-to-Speech (TTS) | 50K TPM · 250 RPM · $22/1M chars | 4,000 / 50,000 | Voice concierge / outbound voice responses |
| `meta-llama/llama-prompt-guard-2-86m` | Prompt-Injection Guard | 30K TPM · 100 RPM · $0.04/1M | 512 / 512 | Website concierge & untrusted file prompt-injection screening |
| `openai/gpt-oss-safeguard-20b` | Safety Classifier | ~1000 t/s · 150K TPM · 1K RPM | 131,072 / 65,536 | Content & policy safety checks |

> **Not on Groq:** Text embeddings (`POST /embeddings`). Keep Copilot vector embeddings on Azure OpenAI (`CONNECT_AZURE_OPENAI_EMBEDDING_DEPLOYMENT`) or keyword search.

---

## 2. API Reference & Code Examples

### 2.1 Models API (`GET /openai/v1/models`)

List all active models available to your Groq API key (useful for health checks and startup verification):

```bash
curl -X GET "https://api.groq.com/openai/v1/models" \
  -H "Authorization: Bearer $CONNECT_GROQ_API_KEY" \
  -H "Content-Type: application/json"
```

```python
import os
import httpx

async def list_groq_models() -> list[dict]:
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {os.environ['CONNECT_GROQ_API_KEY']}"},
        )
        resp.raise_for_status()
        return resp.json()["data"]
```

Retrieve one model: `GET https://api.groq.com/openai/v1/models/{model_id}`

---

### 2.2 Chat Completions (`POST /openai/v1/chat/completions`)

Used by Connect Answer's `LanguageModel` port (Sam outreach, AI agents, intake, orders, compliance, copilot, and website concierge with tools).

```python
import os
import httpx

async def groq_chat_completion(
    *,
    messages: list[dict],
    model: str = "openai/gpt-oss-120b",
    json_mode: bool = False,
    tools: list[dict] | None = None,
    max_completion_tokens: int = 4000,
) -> dict:
    payload: dict = {
        "model": model,
        "messages": messages,
        "max_completion_tokens": max_completion_tokens,
        "temperature": 0.2,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {os.environ['CONNECT_GROQ_API_KEY']}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        resp.raise_for_status()
        return resp.json()
```

---

### 2.3 Vision & OCR (`POST /openai/v1/chat/completions` with `qwen/qwen3.8-27b`)

Used by Connect Answer's `OcrDocumentExtractor` / `importing` pipeline for scanned PDFs, faxes, and images.

**Limits to respect in code:**
- Max request size: **20 MB**
- Max images per request: **3** for `qwen/qwen3.8-27b` (batch multi-page PDFs in groups of <= 3 pages)
- Each image counts as **2,048 input tokens**
- Supports `response_format={"type": "json_object"}` and tool calling.

```python
import base64
import os
import httpx

async def groq_vision_ocr(
    *,
    image_bytes: bytes,
    mime_type: str = "image/png",
    prompt: str = "Extract all structured fields from this document as JSON.",
    model: str = "qwen/qwen3.8-27b",
) -> dict:
    b64 = base64.b64encode(image_bytes).decode("ascii")
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime_type};base64,{b64}"},
                    },
                ],
            }
        ],
        "response_format": {"type": "json_object"},
        "max_completion_tokens": 4096,
        "temperature": 0.0,
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {os.environ['CONNECT_GROQ_API_KEY']}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        resp.raise_for_status()
        return resp.json()
```

---

### 2.4 Audio API (Speech-to-Text & Text-to-Speech)

#### Create Transcription (`POST /openai/v1/audio/transcriptions`)

```python
import os
import httpx

async def groq_transcribe_audio(
    *,
    audio_bytes: bytes,
    filename: str = "call.mp3",
    model: str = "whisper-large-v3-turbo",
) -> dict:
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {os.environ['CONNECT_GROQ_API_KEY']}"},
            files={"file": (filename, audio_bytes)},
            data={"model": model, "response_format": "verbose_json"},
        )
        resp.raise_for_status()
        return resp.json()
```

- **Translate audio to English:** `POST https://api.groq.com/openai/v1/audio/translations` (same multipart form, `whisper-large-v3`)
- **Text-to-Speech:** `POST https://api.groq.com/openai/v1/audio/speech` (`model="canopylabs/orpheus-v1-english"`, `input="..."`, `voice="..."`, `response_format="wav"`)

---

### 2.5 Files API (`/openai/v1/files`)

Used for uploading JSONL input files for the **Batches API** (e.g., bulk overnight outreach drafting or large document backfill jobs).

| Operation | Endpoint |
| :--- | :--- |
| Upload file | `POST https://api.groq.com/openai/v1/files` (`purpose="batch"`) |
| List files | `GET https://api.groq.com/openai/v1/files` |
| Retrieve metadata | `GET https://api.groq.com/openai/v1/files/{file_id}` |
| Download content | `GET https://api.groq.com/openai/v1/files/{file_id}/content` |
| Delete file | `DELETE https://api.groq.com/openai/v1/files/{file_id}` |

```python
import os
import httpx

async def groq_upload_batch_file(jsonl_bytes: bytes, filename: str = "batch.jsonl") -> dict:
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/files",
            headers={"Authorization": f"Bearer {os.environ['CONNECT_GROQ_API_KEY']}"},
            files={"file": (filename, jsonl_bytes, "application/jsonl")},
            data={"purpose": "batch"},
        )
        resp.raise_for_status()
        return resp.json()  # returns {"id": "file_...", ...}
```

---

### 2.6 Batches API (`/openai/v1/batches`)

Asynchronous bulk processing over uploaded JSONL files (lower cost, separate rate-limit pool).

| Operation | Endpoint |
| :--- | :--- |
| Create batch | `POST https://api.groq.com/openai/v1/batches` |
| Retrieve batch | `GET https://api.groq.com/openai/v1/batches/{batch_id}` |
| List batches | `GET https://api.groq.com/openai/v1/batches` |
| Cancel batch | `POST https://api.groq.com/openai/v1/batches/{batch_id}/cancel` |

```python
import os
import httpx

async def groq_create_batch(input_file_id: str, completion_window: str = "24h") -> dict:
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/batches",
            headers={
                "Authorization": f"Bearer {os.environ['CONNECT_GROQ_API_KEY']}",
                "Content-Type": "application/json",
            },
            json={
                "input_file_id": input_file_id,
                "endpoint": "/v1/chat/completions",
                "completion_window": completion_window,
            },
        )
        resp.raise_for_status()
        return resp.json()
```

---

### 2.7 Responses API (Beta — `POST /openai/v1/responses`)

Groq also exposes the OpenAI-compatible Responses API (`POST https://api.groq.com/openai/v1/responses`) for unified stateful/tool-use turns. Connect Answer's `LanguageModel` port currently targets `/v1/chat/completions`, which remains the recommended production endpoint.

---

## 3. Compliance & Security Checklist for Connect Answer

1. **PHI / HIPAA Boundary:** Never send real patient PHI to Groq unless the company has a signed **Groq Enterprise HIPAA BAA** with **Zero Data Retention (ZDR)** enabled. Otherwise, restrict Groq to non-PHI workloads (public website concierge, marketing, dev/stage synthetic data) and route PHI to Azure OpenAI.
2. **Secret Handling:** Store `CONNECT_GROQ_API_KEY` in Azure Key Vault (`kv-connect-stage` / `kv-connect-prod`). Never log the API key, prompt text, or model output.
3. **Metering:** Wrap every `GroqLanguageModel` instance with `metered(..., provider="groq")` in `backend/src/connect/composition/ai/wiring.py` so token usage (`prompt_tokens`, `completion_tokens`) is recorded in the platform database.
4. **Rate Limits:** Map HTTP `429` responses to `LlmRateLimited` so the outbox/workflow worker retries with backoff.
