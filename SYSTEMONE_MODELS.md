# System One Model Availability

## Current State (2026-12-28)

**Only 1 model supports `/v1/systemone`:**
- `kev-4b` (Kev-4B Q4_K_M, Qwen3.5-4B-Base fine-tune with decision head)

## Why Only kev-4b?

The model-router enforces modality routing:
- `modality: decision` → only via `/v1/systemone` (decision models)
- `modality: text` → only via chat APIs
- `modality: audio` → only via `/v1/audio/transcriptions`
- `modality: ocr` → only via `/v1/ocr`

All 39 other models are `modality: text` (chat-based), not decision models.

## Can Other Models Use System One?

**No** — decision capability requires:
1. Model trained with a decision head (like kev-4b's fine-tune)
2. `modality: decision` in the model's YAML config
3. Backend kind in `DECISION_BACKEND_KINDS` (llama.cpp Docker)

Regular chat models (gpt-oss, qwen, gemma, etc.) don't have decision heads and are rejected with:
```json
{"error": "'gemma3n-e4b' is not a decision model"}
```

## Decision Model Backends

The `/v1/systemone` endpoint routes to llama.cpp Docker backends that support the decision model API:
- `docker-cuda` (CUDA GPU)
- `docker-vulkan` (Vulkan GPU)  
- `docker-sycl` (Intel Arc SYCL)
- `docker-cpu` (CPU)

kev-4b runs on: `compute` (CPU), `compute-arc` (Intel Arc Pro B50)

## Future Decision Models

From the router docs:
> Picked 2026-10-23 from every ggml-org decision GGUF that fits the fleet
> (Julia-1, Laya, Kev 0.8B/4B/9B, lev, vllm-d3 edge/lite/nano, Clef-Flash)
> on AutoTV's labeled guide: it ranked programs best (Spearman 0.77-0.79)

Other decision models exist (Julia-1, Laya, Kev-0.8B, Kev-9B, lev, Clef-Flash) but haven't been onboarded to the router yet.

## Workaround for Chat Models

Chat models can approximate decision-mode behavior by:
1. Prompting for structured output (JSON, category names)
2. Using temperature=0 for determinism
3. Parsing the response text

But this requires output tokens and text parsing — defeating System One's advantages:
- Zero output tokens
- Structured probabilities (no parsing)
- Single prefill (no generation)

## file-sorter Impact

Current classifier options:
- **System One**: kev-4b only (3.2x faster, zero output tokens)
- **Chat models**: all 39 text models (slower, need output tokens)

For file-sorter's bulk classification use case:
- Use kev-4b via System One when available
- Fall back to chat models (fast, gpt-oss:20b, etc.) for flexibility

---

**Bottom line**: System One API is generic (any caller can POST /v1/systemone), but only models with `modality: decision` and decision heads can serve it. Currently: kev-4b only.
