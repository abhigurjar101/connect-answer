# Working Model, OCR & Multimodal Extraction Requirements

This document defines the working **OCR, Document Rendering, Azure AI / Vision, and LLM Model stack** implemented for the **Universal Intelligent File Import Engine** (Azure DevOps Task `16981`, FR 1, FR 2, FR 3, FR 14, FR 15, FR 23, FR 24) and sourced through the repository's **Azure DevOps** project (`https://dev.azure.com/dpat1411/Connect%20Answer%20AI/_git/Connect%20Answer%20AI`).

Install the Python dependencies standalone with:

```bash
pip install -r requirements-models.txt
# or inside the uv workspace:
uv sync --frozen --all-packages --group dev
```

---

## 1. Azure DevOps & Azure Subscription Model Sources (Verified)

Verification against the live Azure DevOps remote (`git ls-remote` / `git fetch origin`), CI/CD pipelines (`.azuredevops/pipelines/`), Kubernetes manifests (`deploy/`), and `AIDocs/12-Modernization/ocr/` confirms how models and containers are sourced:

| Source | Artifact / Configuration | Verified Values / Models | Access & Auth Status |
| :--- | :--- | :--- | :--- |
| **Azure DevOps Git (`origin`)** | `https://dev.azure.com/dpat1411/Connect%20Answer%20AI/_git/Connect%20Answer%20AI` | Live remote branches include `origin/ghanshyamj/ocr-engine` (`RoutedDocumentReader`, `triage.py`, `prebuilt-read` + `prebuilt-layout`), `origin/intake-simple` (`ModelFieldReader`, `PageImageReader`, `ModelSecondLook`, `ModelPageSorter`), and `main` | Git remote authenticated natively (`git fetch origin` succeeded) |
| **Azure DevOps Boards** | `https://dev.azure.com/dpat1411/MyOffice%20Answer/` | Work items `16981` (*Universal Intelligent File Import Engine*), `16980`, parent Feature `16715` (*AI Employee Management & Automation*) | Work item specs extracted |
| **Azure Container Registry (CI/CD)** | `.azuredevops/pipelines/build-images.yml`, `deploy.yml`, `variables.yml` | Builds `connect-intelligence` (and 8 sibling images) on `python:3.14-slim-trixie` (`uv 0.13.7`), Trivy-scanned, Syft SBOM + Cosign KMS signed (`azurekms://`), pushed to `acrconnectdevcaai.azurecr.io`, promoted to `acrconnectstage.azurecr.io` (`moaregistry.azurecr.io` on real stage) and `acrconnectprod.azurecr.io` | Pipeline YAML + OpenTofu `modules/acr/` verified; **no Azure Artifacts package feed (`pkgs.dev.azure.com`) is configured** |
| **Azure Key Vault (`deploy/`)** | `deploy/base/secret-provider-classes.yaml`, `deploy/config/{dev,stage,prod}/common.env` | Pulls `connect-azure-openai-api-key`, `connect-azure-openai-endpoint`, `connect-anthropic-api-key`, `connect-intelligence-api-key` from Key Vault (`kv-connect-devcaai`, `kv-connect-stage` / `kv-connectai-stage`, `kv-connect-prod`) | Secret names wired; **local `az` CLI is not signed in** (`az account show` -> run `az login`) |
| **Cluster Intelligence Deployment** | `deploy/base/intelligence/deployment.yaml`, `infrastructure/docker/intelligence.Dockerfile`, `hosts/intelligence/app.py` | Dedicated AKS OCR/ML container (`1–4 CPU`, `2–6Gi` RAM, currently `replicas: 0` with `/health/{live,ready,startup}`) | Container & K8s scaffolding ready |

---

## 2. Production & Azure-Sourced Models (`Settings` + `deploy/`)

| Model / Engine | Adapter Class & File | Configured Model / Deployment | Config & Secret Binding |
| :--- | :--- | :--- | :--- |
| **Azure OpenAI Chat / Reasoning / Vision** | `AzureOpenAiLanguageModel` (`backend/src/connect/integrations/llm/azure/client.py`) | **`gpt-5`** (`deploy/config/dev/common.env`), API version **`2025-04-01-preview`** (Settings default `2024-10-21`); supports `gpt-5`/`o1`/`o3`/`o4` reasoning (`reasoning_effort="low"`, `16000` tokens) and base64 PNG `image_url` (`detail: "high"`) | `CONNECT_AZURE_OPENAI_ENDPOINT`, `CONNECT_AZURE_OPENAI_API_KEY`, `CONNECT_AZURE_OPENAI_DEPLOYMENT`, `CONNECT_AZURE_OPENAI_API_VERSION` |
| **Azure OpenAI Embeddings** | `connect.composition.ai.copilot` / `knowledge/wiring.py` | Tenant vector embeddings via `pgvector` (falls back to local hashing embedding in dev) | `CONNECT_AZURE_OPENAI_EMBEDDING_DEPLOYMENT` |
| **Azure AI Document Intelligence** | `AzureDocumentReader` (`backend/src/connect/integrations/documents/azure.py`) | **`prebuilt-layout`** (API `2024-11-30`, checkboxes + tables + word boxes/confidence) and **`prebuilt-read`** (API `2024-11-30`, lower-cost text + handwriting lines on `origin/ghanshyamj/ocr-engine` via `RoutedDocumentReader`), optional `features=barcodes` | `CONNECT_INTAKE_DOCUMENT_READER_ENDPOINT`, `CONNECT_INTAKE_DOCUMENT_READER_KEY`, `CONNECT_INTAKE_DOCUMENT_READER_BARCODES` |
| **Azure Content Understanding** | Evaluated in `AIDocs/12-Modernization/ocr/engines.md` | Managed schema-based extraction candidate for referral letters & clinical notes | January benchmark Arm 5 |
| **Anthropic Claude** | `AnthropicLanguageModel`, `AnthropicVisionLanguageModel` (`llm/anthropic/client.py`, `llm/vision.py`) | **`claude-opus-5-5`** (`concierge_model`), **`claude-sonnet-5-5`** (`outreach_model` for Sam & metered fallback), `claude-sonnet-4-5` (standalone Vision adapter default) | `CONNECT_ANTHROPIC_API_KEY`, `CONNECT_CONCIERGE_MODEL`, `CONNECT_OUTREACH_MODEL` |
| **Azure Speech / Translator / TTS** | `Settings` (`backend/src/connect/platform/config/settings.py`) | Neural voices **`en-US-JennyNeural`**, **`es-US-PalomaNeural`**, North America PHI translator (`api-nam.cognitive.microsofttranslator.com`) | `CONNECT_AZURE_SPEECH_*`, `CONNECT_AZURE_TRANSLATOR_*`, `CONNECT_AZURE_TTS_*` |

---

## 3. Runtime & Non-Prod / Local Working OCR & Vision Stack

| Component | Verified Requirement | Notes |
| :--- | :--- | :--- |
| **Python** | `>=3.14` (verified `3.14.3`) | Required by root `pyproject.toml`, `backend/pyproject.toml`, and `python:3.14-slim-trixie` |
| **Host OCR (macOS offline)** | Xcode CLI `swiftc` + `Vision.framework` (`Apple Swift 6.3.3`) | Compiles on-demand `VNRecognizeTextRequest` (`.accurate`, `usesLanguageCorrection = true`) in `.local/bin` via `LocalVisionDocumentReader` |
| **Host OCR (Linux/non-macOS)** | `tesseract-ocr` + optional `pytesseract` | Automatic fallback in `LocalVisionDocumentReader._ocr_with_pytesseract` |
| **PDF Rasterizer & Triage** | `pypdfium2>=4.30` (`5.15.2`) | Renders PDF pages to RGB PNG at `1.5x–3.0x` scale targeting `1800px` width (up to `12` pages); free local text/blank/duplicate triage (`triage.py` on `ocr-engine`) |
| **Image Normalizer** | `pillow>=11.0` (`13.0.0`) | EXIF transpose, multi-frame iteration, LANCZOS resize (`<900px` upscaled toward `1200–2400px`) |
| **PDF Text Layer & Office Parsers** | `pypdf>=5.0` (`7.1.0`), `python-docx>=1.1` (`1.2.0`), `openpyxl>=3.1` (`3.1.5`), `xlrd>=2.0` (`2.0.2`) | Native PDF text check, Word tables/paragraphs, merged-cell Excel propagation (`data_only=True`), `.xls` workbooks |

---

## 4. DocumentReader & Multimodal Model Precedence (Universal Import Engine)

### A. Document Reader (`build_document_reader` in `composition/importing/wiring.py`)

1. `AzureDocumentReader` (when `CONNECT_INTAKE_DOCUMENT_READER_ENDPOINT` and `_KEY` are configured).
2. `LocalVisionDocumentReader` (active in non-prod via `CompositeDocumentReader`, powering `scripts/dev/run_importing_api.py` on `127.0.0.1:8008`).

### B. Multimodal Vision & Semantic Mapping (`build_importing_model` & `_select_vision_model`)

1. **`AzureOpenAiLanguageModel`** (`CONNECT_AZURE_OPENAI_*` — allowed in prod & dev, metered under `employee="importing"`).
2. **`GeminiVisionLanguageModel`** (`gemini-2.5-flash` / `gemini-2.5-pro`, non-prod `CONNECT_GEMINI_API_KEY`).
3. **`OpenAiVisionLanguageModel`** (`gpt-4.1` / `gpt-4o`, non-prod `CONNECT_OPENAI_API_KEY`).
4. **`AnthropicVisionLanguageModel`** (`settings.outreach_model` / `claude-sonnet-4-5`, non-prod `CONNECT_ANTHROPIC_API_KEY`).
5. **`OllamaVisionLanguageModel`** (local `CONNECT_OLLAMA_BASE_URL=http://127.0.0.1:11434` + `CONNECT_OLLAMA_VISION_MODEL`, auto-detects `vl`, `vision`, `llava`, `minicpm-v`, `gemma3`, `pixtral`, `mistral-small3`).
6. **Deterministic Local Spatial + Entity Fallback:** Bounding-box spatial table reconstruction (`ocr-table`), key-value contact-card extraction (`ocr`), delimited/email extraction, and line-level fallback when no LLM key is set.

---

## 5. Open-Weight Governance & PHI Boundaries (`AIDocs/12-Modernization/ocr/`)

- **Approved Self-Hosted / Benchmark Engines (Apache 2.0, MIT, or BSD only — Open Decision #6):**
  - Detector/Print OCR: **PaddleOCR 3.x (`PP-OCRv5`)** (Apache 2.0), **docTR** (Apache 2.0), **Tesseract** (Apache 2.0).
  - Handwriting Crop Specialist: **TrOCR** (MIT).
  - Open Vision-Language Models (`NC T4` / `A100` GPU VM inside Azure subscription): **Qwen2.5-VL / Qwen3-VL 7B**, **olmOCR**, **Granite-Docling**, **PaddleOCR-VL**, **DeepSeek-OCR** (proposed values must still pass OCR word evidence grounding).
- **Explicitly Excluded:**
  - **Surya** and **MinerU** (excluded due to GPL / AGPL / revenue-capped weights).
  - **External Hosted OCR outside the Azure BAA boundary for production PHI** (`Mistral OCR`, Google, AWS, Mindee cloud — Gemini/OpenAI adapters in `wiring.py` are strictly gated to `settings.env != "prod"`).

---

## 6. Extraction Guardrails & Verification Checklist

- **Evidence & Uncertainty (`OcrDocumentExtractor`, prompt `import-extract-v2`):**
  - Attaches up to `_MAX_VISION_PAGES = 6` PNG pages (`_MAX_RENDER_PAGES = 12` for OCR) alongside `<untrusted_document>` text (`[:30_000]` chars), tools disabled.
  - Flags values below `_CONFIDENCE_THRESHOLD = 0.85` (or deterministic fallback records without AI verification) as `ExtractionUncertainty` for Step 2 human review.
  - Wraps production calls in `MeteredLanguageModel` handling `AiFeatureSwitchedOff` / `AiLimitReached` via deterministic fallback.

```bash
# 1. Start local Importing & OCR API (uses LocalVisionDocumentReader by default):
IMPORTING_API_PORT=8008 .venv/bin/python scripts/dev/run_importing_api.py

# 2. Validate package & model requirements compatibility:
uv pip check --python .venv/bin/python
uv pip install --dry-run --offline --python .venv/bin/python -r requirements-models.txt

# 3. Run OCR, parser, dedup, and vision test suite + gates:
uv run pytest backend/src/connect/modules/importing/tests -v
uv run lint-imports
```
