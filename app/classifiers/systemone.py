"""System One classifier for typed decisions via model-router's /v1/systemone.

Uses decision models (kev-4b) that return probability distributions over
criteria instead of generating text. Zero output tokens = faster + cheaper.
"""

import asyncio
import logging

import httpx

from ..categories import CategoryPath, UNKNOWN_CATEGORY
from ..config import config
from ..rate_limiter import TokenBucket
from ..utils import log
from ..metrics import Metric
from ..folder_action import FolderAction, FolderActionRequest
from .base import Classifier, ClassifierResponse, FolderActionResponse

# Status codes worth retrying: rate limit, service unavailable, overloaded.
RETRYABLE_STATUS = (429, 503, 529)

# Decision backends accept 2-10 criteria per question. Classify by walking the
# configured category tree top-down so each comparison stays within one
# request; independently normalized chunks are not comparable across requests.
# A one-child branch is expanded without a question because the backend
# requires at least two criteria.
MAX_CRITERIA = 10
MAX_STATE_CHARS = 2048


class SystemOneClassifier(Classifier):
    """System One API classifier for decision models."""

    def __init__(
        self,
        url: str,
        model: str,
        caller_token: str,
        max_concurrency: int | None = None,
        timeout: float = 120.0,
        rate_limit: float | None = None,
        burst: int = 10,
    ):
        if not url:
            raise ValueError("SystemOneClassifier requires a non-empty url")
        if not model:
            raise ValueError("SystemOneClassifier requires a model name")
        if not caller_token:
            raise ValueError("SystemOneClassifier requires a non-empty caller_token")

        self.url = url.rstrip("/")
        self.model = model
        self.caller_token = caller_token
        self.sem = asyncio.Semaphore(max_concurrency or config.SYSTEMONE_WORKERS)
        self.rate_limiter = TokenBucket(rate, burst) if (rate := rate_limit) else None

        self.headers = {
            "Content-Type": "application/json",
            "X-Caller-Token": caller_token,
        }

        self.client = httpx.AsyncClient(timeout=timeout, headers=self.headers)
        self._logger = logging.getLogger("cleaner")

    async def close(self):
        await self.client.aclose()

    def display_name(self) -> str:
        return f"systemone({self.url}, {self.model})"

    def is_ai(self) -> bool:
        return True

    def _build_category_criteria(self) -> list[str]:
        """Build a flattened criteria list covering all category paths.

        This is retained for configuration validation and diagnostics. Actual
        classification uses tree-aware root/child criteria so probabilities are
        always compared within the same System One question.
        """
        categories = config.categories
        flat = categories.flattened_lists()
        criteria = []
        for parent, children in flat.items():
            for child in children:
                criteria.append(f"{parent}/{child}")
        for parent in flat:
            if not flat[parent]:
                criteria.append(parent)
        return criteria

    def _root_criteria(self) -> list[str]:
        return sorted(config.categories.categories())

    def _child_criteria(self, category_path: CategoryPath) -> list[str]:
        children = config.categories.children_of(category_path)
        return [f"{category_path}/{child}" for child in children]

    def _state_text(
        self,
        name: str,
        source_path: str,
        mime: str,
        payload_sample: str,
        context: dict,
        rule_hint_value: str | None,
    ) -> str:
        lines = [
            f"File: {name}",
            f"Path: {source_path}",
            f"MIME: {mime}",
        ]

        if rule_hint_value:
            lines.append(f"Rule Hint: {rule_hint_value}")

        metadata = context.get("metadata")
        if metadata:
            metadata_lines = []
            for key, value in metadata.items():
                if value and key not in ("name", "rel_path", "mime"):
                    metadata_lines.append(f"{key}: {value}")
            if metadata_lines:
                lines.append("Metadata:")
                lines.extend(f"  {line}" for line in metadata_lines[:10])

        lines.append("Content:")
        lines.append(payload_sample or "")
        return "\n".join(lines)[:MAX_STATE_CHARS]

    @staticmethod
    def _criteria_from_answer(question: dict, answer: dict) -> list[str]:
        if not answer:
            raise RuntimeError("No category answer in System One response")
        answer_type = answer.get("type")
        if answer_type != "score":
            raise RuntimeError(f"Expected score answer, got {answer_type}")
        if "probabilities" not in answer:
            raise RuntimeError("No category probabilities in System One response")
        probabilities = answer["probabilities"]
        if not probabilities:
            raise RuntimeError("System One returned empty probabilities")
        legend = answer.get("legend", {})
        criteria = question["criteria"]
        labels: list[str] = []
        for index, fallback in enumerate(criteria):
            value = legend.get(str(index), fallback)
            labels.append(str(value))
        return labels

    @staticmethod
    def _best_choice(
        criteria: list[str], answer: dict
    ) -> tuple[str, float, float | None, int]:
        probabilities = answer["probabilities"]
        best_raw_index, best_prob = max(probabilities.items(), key=lambda item: item[1])
        try:
            best_index = int(best_raw_index)
        except (ValueError, TypeError) as exc:
            raise RuntimeError(
                f"Invalid System One probability index: {best_raw_index!r}"
            ) from exc
        if not 0 <= best_index < len(criteria):
            raise RuntimeError(
                f"System One probability index out of range: {best_raw_index!r} for {len(criteria)} criteria"
            )
        legend = answer.get("legend", {})
        category = str(legend.get(best_raw_index, criteria[best_index]))
        return category, float(best_prob), answer.get("confidence"), best_index

    async def classify(
        self,
        name: str,
        rel_path: str,
        mime: str,
        sample: str,
        hint: dict | None = None,
    ) -> ClassifierResponse:
        if sample is None:
            sample = ""

        context = hint or {}
        payload_sample = sample[: config.MAX_CONTENT_PEEK]
        source_path = context.get("source_path", rel_path)

        rule_hint_value = context.get("rule_category_path", context.get("rule_hint"))
        state_text = self._state_text(
            name, source_path, mime, payload_sample, context, rule_hint_value
        )
        root_criteria = self._root_criteria()
        rule_target = (
            config.categories.normalize_result(
                rule_hint_value, fallback_text=rule_hint_value
            )
            if rule_hint_value
            else None
        )

        async def _call() -> ClassifierResponse:
            try:
                log.debug(
                    f"systemone: POST classify name={name} rel={rel_path} mime={mime} model={self.model}"
                )

                category_path: CategoryPath | None = None
                best_prob = 0.0
                usage: dict = {}
                confidence: float | None = None
                last_answer: dict = {}
                depth = 0

                while True:
                    while category_path is not None:
                        next_criteria = self._child_criteria(category_path)
                        if len(next_criteria) != 1:
                            break
                        child_path = config.categories.normalize_result(
                            next_criteria[0], fallback_text=next_criteria[0]
                        )
                        if child_path is None:
                            raise RuntimeError(
                                f"Single child was not canonical: {next_criteria[0]!r}"
                            )
                        category_path = child_path

                    if category_path is None:
                        question_criteria = root_criteria
                    else:
                        question_criteria = self._child_criteria(category_path)

                    if not question_criteria:
                        break
                    if len(question_criteria) > MAX_CRITERIA:
                        raise RuntimeError(
                            f"Category node has more than {MAX_CRITERIA} children: "
                            f"{category_path or 'root'}"
                        )

                    question = {
                        "type": "score",
                        "criteria": question_criteria,
                        "instructions": "Which category best fits this file?",
                    }
                    payload = {
                        "model": self.model,
                        "state": state_text,
                        "questions": {"category": question},
                    }

                    # Retry on 429/503/529 with exponential backoff, respecting Retry-After.
                    # Adjusts token bucket size via AIMD (Additive Increase, Multiplicative Decrease).
                    max_retries = 3
                    resp = None
                    for attempt in range(max_retries):
                        try:
                            resp = await self.client.post(
                                f"{self.url}/v1/systemone",
                                json=payload,
                                headers={"X-Use-Case": "classify"},
                            )
                            resp.raise_for_status()
                            if self.rate_limiter:
                                self.rate_limiter.on_success()
                            break
                        except httpx.HTTPStatusError as exc:
                            if (
                                exc.response.status_code in RETRYABLE_STATUS
                                and attempt < max_retries - 1
                            ):
                                if self.rate_limiter:
                                    self.rate_limiter.on_failure()
                                retry_after = exc.response.headers.get("Retry-After")
                                wait = (
                                    float(retry_after) if retry_after else 1.5**attempt
                                )
                                log.warning(
                                    f"systemone: rate limited ({exc.response.status_code}), "
                                    f"retrying in {wait:.1f}s (attempt {attempt + 1}/{max_retries})"
                                )
                                await asyncio.sleep(wait)
                                continue
                            raise

                    if resp is None:
                        raise RuntimeError("Max retries exhausted")

                    response_data = resp.json()
                    depth += 1

                    if "error" in response_data:
                        error_msg = response_data["error"]
                        log.error(f"System One error: {error_msg}")
                        return ClassifierResponse(
                            UNKNOWN_CATEGORY,
                            metrics={
                                "error": error_msg,
                                "model": self.model,
                                "endpoint": self.url,
                                "usage": response_data.get("usage", {}),
                            },
                            error=Exception(error_msg),
                            error_context={"name": name, "rel_path": rel_path},
                        )

                    usage.update(response_data.get("usage", {}))
                    answer = response_data.get("answers", {}).get("category", {})
                    criterion_labels = self._criteria_from_answer(question, answer)
                    category_str, prob, answer_confidence, _best_index = (
                        self._best_choice(criterion_labels, answer)
                    )
                    last_answer = answer
                    confidence = answer_confidence

                    if category_path is None:
                        normalized_root = config.categories.normalize_result(
                            category_str, None, fallback_text=category_str
                        )
                        if normalized_root is None or len(normalized_root) != 1:
                            raise RuntimeError(
                                f"Root category was not canonical: {category_str!r}"
                            )
                        category_path = normalized_root
                        best_prob = prob
                        if not self._child_criteria(category_path):
                            break
                        if rule_target and category_path == rule_target:
                            break
                    elif prob >= best_prob:
                        normalized_child = config.categories.normalize_result(
                            category_str, None, fallback_text=category_str
                        )
                        if normalized_child is None:
                            raise RuntimeError(
                                f"Child category was not canonical: {category_str!r}"
                            )
                        category_path = normalized_child
                        best_prob = prob
                        if not self._child_criteria(category_path):
                            break
                        if rule_target and category_path == rule_target:
                            break
                    else:
                        break

                    if category_path == UNKNOWN_CATEGORY:
                        break
                    if rule_target and category_path == rule_target:
                        break

                    # Fall through to the beginning of the walk so one-child
                    # branches are expanded before the next score question.

                if category_path is None:
                    raise RuntimeError("System One did not choose a root category")
                normalized_category = config.categories.normalize_result(
                    category_path, fallback_text=str(category_path)
                )
                if normalized_category is None:
                    error = RuntimeError(f"Unable to normalize: {category_path!r}")
                    return ClassifierResponse(
                        UNKNOWN_CATEGORY,
                        metrics={
                            "category": str(UNKNOWN_CATEGORY),
                            "probability": best_prob,
                            "confidence": confidence,
                            "passes": depth,
                            "model": self.model,
                            "endpoint": self.url,
                            "usage": usage,
                            "last_answer": last_answer,
                            "error": str(error),
                        },
                        error=error,
                        error_context={"name": name, "rel_path": rel_path},
                    )

                metrics = {
                    "category": str(normalized_category),
                    "probability": best_prob,
                    "confidence": confidence,
                    "passes": depth,
                    "model": self.model,
                    "endpoint": self.url,
                    "usage": usage,
                    "last_answer": last_answer,
                }

                log.debug(
                    f"systemone: response classify name={name} -> {normalized_category} "
                    f"(prob={best_prob:.3f}, conf={confidence if confidence is not None else 'N/A'}, "
                    f"passes={depth})"
                )
                return ClassifierResponse(normalized_category, metrics)

            except Exception as exc:
                log.error(f"SystemOne classify error: {exc}")
                return ClassifierResponse(
                    UNKNOWN_CATEGORY,
                    metrics={
                        "error": str(exc),
                        "model": self.model,
                        "endpoint": self.url,
                    },
                    error=exc,
                    error_context={"name": name, "rel_path": rel_path},
                )

        async with self.sem:
            metric = Metric()
            return await metric.timed_async(_call)

    def advise_folder_action(
        self, request: FolderActionRequest
    ) -> FolderActionResponse:
        """System One folder action decision.

        Returns probability distribution over folder actions and picks the highest.
        """
        if request.total_files == 0:
            return FolderActionResponse.decision(
                request.rule_hint or FolderAction.KEEP, reason="systemone:empty_folder"
            )

        # Build state from folder info
        lines = [
            f"Folder: {request.folder_name}",
            f"Path: {request.folder_path}",
            f"Total files: {request.total_files}",
        ]

        if request.children:
            lines.append("Children:")
            for child in request.children[:20]:  # Limit to first 20
                child_type = child.get("type", "file")
                child_name = child.get("name", "")
                lines.append(f"  {child_name} ({child_type})")

        state_text = "\n".join(lines)

        criteria = ["keep", "keep_except", "disaggregate"]
        payload = {
            "model": self.model,
            "state": state_text,
            "questions": {
                "action": {
                    "type": "score",
                    "criteria": criteria,
                    "instructions": "What should happen to this folder?",
                }
            },
        }

        try:
            # Synchronous for now
            with httpx.Client(
                timeout=self.client.timeout, headers=dict(self.client.headers)
            ) as client:
                resp = client.post(
                    f"{self.url}/v1/systemone",
                    json=payload,
                    headers={"X-Use-Case": "folder-action"},
                )
                resp.raise_for_status()

                response_data = resp.json()

                if "error" in response_data:
                    error_msg = response_data["error"]
                    log.warning(
                        f"System One folder action error: {error_msg}, using hint"
                    )
                    return FolderActionResponse.decision(
                        request.rule_hint or FolderAction.DISAGGREGATE,
                        reason="systemone:error",
                    )

                answer = response_data.get("answers", {}).get("action", {})
                if not answer or "probabilities" not in answer:
                    log.warning("System One: no action answer, using hint")
                    return FolderActionResponse.decision(
                        request.rule_hint or FolderAction.DISAGGREGATE,
                        reason="systemone:no_answer",
                    )

                # Find best action
                probabilities = answer["probabilities"]
                legend = answer.get("legend", {})

                if not probabilities:
                    return FolderActionResponse.decision(
                        request.rule_hint or FolderAction.DISAGGREGATE,
                        reason="systemone:no_probabilities",
                    )

                best_idx = max(probabilities.keys(), key=lambda k: probabilities[k])
                best_prob = probabilities[best_idx]

                if legend and best_idx in legend:
                    action_str = legend[best_idx]
                else:
                    try:
                        idx_int = int(best_idx)
                    except (ValueError, TypeError):
                        idx_int = -1
                    if 0 <= idx_int < len(criteria):
                        action_str = criteria[idx_int]
                    else:
                        action_str = "disaggregate"

                try:
                    action = FolderAction.from_string(action_str)
                    log.info(
                        "systemone_folder_response",
                        folder=request.folder_path,
                        action=action_str,
                        probability=best_prob,
                        model=self.model,
                    )
                    return FolderActionResponse.decision(
                        action, reason=f"systemone:prob={best_prob:.3f}"
                    )
                except ValueError:
                    log.warning(
                        f"System One returned invalid action: {action_str}, using hint"
                    )
                    return FolderActionResponse.decision(
                        request.rule_hint or FolderAction.DISAGGREGATE,
                        reason="systemone:invalid_action",
                    )

        except Exception as exc:
            log.warning(f"SystemOne folder advise failed: {exc}")
            return FolderActionResponse.decision(
                request.rule_hint or FolderAction.DISAGGREGATE, reason="systemone:error"
            )

    def ensure_available(self) -> bool:
        """Check if System One endpoint is available."""
        try:
            with httpx.Client(
                timeout=10.0, headers=dict(self.client.headers)
            ) as client:
                # Try to list models
                log.debug(
                    f"systemone: checking {self.url}/v1/models for model {self.model}"
                )
                resp = client.get(f"{self.url}/v1/models")
                resp.raise_for_status()

                data = resp.json()
                model_ids = [
                    m.get("id") for m in data.get("data", []) if isinstance(m, dict)
                ]
                log.debug(f"systemone: found {len(model_ids)} models at {self.url}")

                if not model_ids:
                    log.debug(f"systemone: no models available at {self.url}")
                    return False

                # Check if our model is available
                if self.model not in model_ids:
                    # Try with backend prefix (e.g., "compute:kev-4b")
                    prefixed_models = [
                        m for m in model_ids if m.endswith(f":{self.model}")
                    ]
                    if not prefixed_models:
                        log.warning(
                            f"systemone: model '{self.model}' not found at {self.url}. "
                            f"Available decision models: {[m for m in model_ids if 'kev' in m.lower()]}"
                        )
                        return False

                log.info(f"System One endpoint OK at {self.url}, model: {self.model}")
                return True

        except Exception as e:
            log.debug(f"systemone: endpoint check failed for {self.url}: {e}")
            return False
