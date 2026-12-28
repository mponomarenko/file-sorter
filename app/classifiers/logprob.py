"""Classifier for chat models read via first-token label log-probabilities.

The answer is never generated: the prompt asks for one option number, the
request generates a single token with top_logprobs, and the category is the
probability-weighted label index (app/logprob_score.py). This runs on any
chat model, including ones already warm for other traffic (the router's
warm-scorer alias), so it needs no decision fine-tune and no dedicated RAM.

Categories are offered in two passes because labels are single digits: first
the top-level branch, then the leaves inside the winning branch. Every pass
answers at most 10 options, so this supports arbitrary category trees.
"""

import asyncio
import logging
import math

import httpx

from ..categories import UNKNOWN_CATEGORY
from ..config import config
from ..folder_action import FolderAction, FolderActionRequest
from ..logprob_score import digit_score
from ..metrics import Metric
from ..rate_limiter import TokenBucket
from ..utils import log
from .base import Classifier, ClassifierResponse, FolderActionResponse

# Status codes worth retrying: rate limit, service unavailable, overloaded.
RETRYABLE_STATUS = (429, 503, 529)

FOLDER_CRITERIA = ("keep", "keep_except", "disaggregate")

# Labels are single digits, so no pass may offer more than this many options.
MAX_OPTIONS = 10


class LogprobClassifier(Classifier):
    """Chat-model classifier answered by first-token log-probabilities."""

    def __init__(
        self,
        url: str,
        model: str,
        caller_token: str,
        max_concurrency: int = 4,
        timeout: float = 120.0,
        rate_limit: float | None = None,
        burst: int = 10,
    ):
        if not url:
            raise ValueError("LogprobClassifier requires a non-empty url")
        if not model:
            raise ValueError("LogprobClassifier requires a model name")
        if not caller_token:
            raise ValueError("LogprobClassifier requires a non-empty caller_token")

        self.url = url.rstrip("/")
        self.model = model
        self.caller_token = caller_token
        self.sem = asyncio.Semaphore(max_concurrency)
        self.rate_limiter = TokenBucket(rate, burst) if (rate := rate_limit) else None

        headers = {"Content-Type": "application/json", "X-Caller-Token": caller_token}
        self.client = httpx.AsyncClient(timeout=timeout, headers=headers)
        self._logger = logging.getLogger("cleaner")

        self.branches: tuple[str, ...] = self._collect_branches()
        self.branches_options = self._options(self.branches)
        self.leaves_by_branch: dict[str, tuple[str, ...]] = {
            branch: self._collect_leaves(branch) for branch in self.branches
        }
        self.leaves_options_by_branch: dict[str, str] = {
            branch: self._options(leaves)
            for branch, leaves in self.leaves_by_branch.items()
        }
        self._check_capacity()

    async def close(self):
        await self.client.aclose()

    def display_name(self) -> str:
        return f"logprob({self.url}, {self.model})"

    def is_ai(self) -> bool:
        return True

    @staticmethod
    def _options(names: tuple[str, ...]) -> str:
        return "\n".join(f"{i}. {name}" for i, name in enumerate(names))

    def _collect_branches(self) -> tuple[str, ...]:
        flat = config.categories.flattened_lists()
        return tuple(sorted(flat))

    def _collect_leaves(self, branch: str) -> tuple[str, ...]:
        flat = config.categories.flattened_lists()
        leaves = tuple(f"{branch}/{child}" for child in flat.get(branch, []))
        if not leaves:
            return (branch,)
        return leaves

    def _check_capacity(self) -> None:
        if len(self.branches) > MAX_OPTIONS:
            raise ValueError(
                f"Category tree has {len(self.branches)} top-level groups; logprob "
                f"classifier needs at most {MAX_OPTIONS}"
            )
        for branch, leaves in self.leaves_by_branch.items():
            if len(leaves) > MAX_OPTIONS:
                raise ValueError(
                    f"Category '{branch}' has {len(leaves)} subcategories; logprob "
                    f"classifier needs at most {MAX_OPTIONS} per branch"
                )

    async def _post_single_token(self, prompt: str, use_case: str) -> dict[int, float]:
        """One generation-less request: probability mass per offered digit.

        Retries on 429/503/529 with exponential backoff, respecting Retry-After header.
        Adjusts token bucket size via AIMD (Additive Increase, Multiplicative Decrease).
        """
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 1,
            "temperature": 0,
            "logprobs": True,
            "top_logprobs": 20,
        }
        max_retries = 3
        for attempt in range(max_retries):
            try:
                resp = await self.client.post(
                    f"{self.url}/v1/chat/completions",
                    json=payload,
                    headers={"X-Use-Case": use_case},
                )
                resp.raise_for_status()
                if self.rate_limiter:
                    self.rate_limiter.on_success()
                choice = resp.json()["choices"][0]
                return choice["logprobs"]["content"][0]["top_logprobs"]
            except httpx.HTTPStatusError as exc:
                if (
                    exc.response.status_code in RETRYABLE_STATUS
                    and attempt < max_retries - 1
                ):
                    if self.rate_limiter:
                        self.rate_limiter.on_failure()
                    retry_after = exc.response.headers.get("Retry-After")
                    wait = float(retry_after) if retry_after else 1.5**attempt
                    log.warning(
                        f"logprob: rate limited ({exc.response.status_code}), "
                        f"retrying in {wait:.1f}s (attempt {attempt + 1}/{max_retries})"
                    )
                    await asyncio.sleep(wait)
                    continue
                raise
        raise RuntimeError("Max retries exhausted")

    @staticmethod
    def _weighted_digit(top: list[dict], max_label: int) -> float | None:
        """Probability-weighted label index, or None when labels lack mass."""
        probs: dict[int, float] = {}
        for entry in top:
            digit = digit_score(str(entry["token"]))
            if digit is not None and 0 <= digit <= max_label:
                probs[digit] = probs.get(digit, 0.0) + math.exp(float(entry["logprob"]))
        mass = sum(probs.values())
        if mass < 0.5:
            return None
        return sum(digit * p for digit, p in probs.items()) / mass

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

        lines = [f"File: {name}", f"Path: {source_path}", f"MIME: {mime}"]
        if rule_hint_value:
            lines.append(f"Rule Hint: {rule_hint_value}")
        lines.append("Content Sample:")
        lines.append(payload_sample or "")
        state = "\n".join(lines)

        async def _call() -> ClassifierResponse:
            try:
                log.debug(
                    f"logprob: POST classify name={name} rel={rel_path} model={self.model}"
                )
                # Pass 1: top-level branch.
                branch_prompt = (
                    f"Which group does this file belong to?\n\n{state}\n\n"
                    f"Groups:\n{self.branches_options}\n\n"
                    "Answer with one group number."
                )
                branch_top = await self._post_single_token(branch_prompt, "classify")
                branch_score = self._weighted_digit(branch_top, len(self.branches) - 1)
                if branch_score is None:
                    raise ValueError(
                        "group pass: no probability mass on offered digits"
                    )
                branch_idx = round(branch_score)
                if not 0 <= branch_idx < len(self.branches):
                    raise ValueError(
                        f"group pass: answer {branch_idx} outside offered groups"
                    )
                branch = self.branches[branch_idx]

                # Pass 2: leaves inside the winning branch (skipped when the
                # branch is a single category).
                leaves = self.leaves_by_branch[branch]
                category_str = branch
                leaf_score = 0.0
                if len(leaves) > 1:
                    leaf_prompt = (
                        f"Which subcategory does this file belong to?\n\n{state}\n\n"
                        f"Subcategories:\n{self.leaves_options_by_branch[branch]}\n\n"
                        "Answer with one subcategory number."
                    )
                    leaf_top = await self._post_single_token(leaf_prompt, "classify")
                    leaf_score = self._weighted_digit(leaf_top, len(leaves) - 1)
                    if leaf_score is None:
                        raise ValueError(
                            "subcategory pass: no probability mass on offered digits"
                        )
                    leaf_idx = round(leaf_score)
                    if not 0 <= leaf_idx < len(leaves):
                        raise ValueError(
                            f"subcategory pass: answer {leaf_idx} outside offered subcategories"
                        )
                    category_str = leaves[leaf_idx]

                metrics = {
                    "logprob_score": round(branch_score, 4),
                    "logprob_leaf_score": round(leaf_score, 4),
                    "category": category_str,
                    "branch": branch,
                    "model": self.model,
                    "endpoint": self.url,
                }
                log.debug(
                    f"logprob: response classify name={name} -> {category_str} "
                    f"(branch={branch_idx}@{branch_score:.2f}, leaf@{leaf_score:.2f})"
                )

                normalized_path = config.categories.normalize_result(
                    category_str, None, fallback_text=category_str
                )
                if normalized_path is None:
                    return ClassifierResponse(
                        UNKNOWN_CATEGORY,
                        metrics={
                            **metrics,
                            "error": f"Unable to normalize: {category_str!r}",
                        },
                        error=ValueError(f"Unable to normalize: {category_str!r}"),
                        error_context={"name": name, "rel_path": rel_path},
                    )
                return ClassifierResponse(normalized_path, metrics)

            except ValueError as exc:
                metrics = {"error": str(exc), "model": self.model, "endpoint": self.url}
                return ClassifierResponse(
                    UNKNOWN_CATEGORY,
                    metrics=metrics,
                    error=exc,
                    error_context={"name": name, "rel_path": rel_path},
                )
            except Exception as exc:
                log.error(f"Logprob classify error: {exc}")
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
            if self.rate_limiter:
                await self.rate_limiter.acquire()
            metric = Metric()
            return await metric.timed_async(_call)

    def advise_folder_action(
        self, request: FolderActionRequest
    ) -> FolderActionResponse:
        """Folder action by the same single-token read over three labels.

        Synchronous like the other AI classifiers; the planner dispatches
        this through a thread-pool executor.
        """
        if request.total_files == 0:
            return FolderActionResponse.decision(
                request.rule_hint or FolderAction.KEEP, reason="logprob:empty_folder"
            )

        lines = [f"Folder: {request.folder_name}", f"Path: {request.folder_path}"]
        for child in request.children[:20]:
            lines.append(f"  {child.get('name', '')} ({child.get('type', 'file')})")
        state = "\n".join(lines)
        prompt = (
            f"What should happen to this folder?\n\n{state}\n\n"
            f"Options:\n{self._options(FOLDER_CRITERIA)}\n\n"
            "Answer with one option number."
        )

        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 1,
            "temperature": 0,
            "logprobs": True,
            "top_logprobs": 20,
        }
        try:
            # Use a fresh sync client because this interface is called from a
            # worker thread while the classifier's async client belongs to the
            # orchestrator event loop.
            with httpx.Client(
                timeout=self.client.timeout, headers=dict(self.client.headers)
            ) as client:
                resp = client.post(
                    f"{self.url}/v1/chat/completions",
                    json=payload,
                    headers={"X-Use-Case": "folder-action"},
                )
                resp.raise_for_status()
                top = resp.json()["choices"][0]["logprobs"]["content"][0][
                    "top_logprobs"
                ]
            score = self._weighted_digit(top, len(FOLDER_CRITERIA) - 1)
            if score is None:
                raise ValueError("no probability mass on offered digits")
            best = min(range(len(FOLDER_CRITERIA)), key=lambda i: abs(score - i))
            action = FolderAction.from_string(FOLDER_CRITERIA[best])
            log.info(
                "logprob_folder_response",
                folder=request.folder_path,
                action=FOLDER_CRITERIA[best],
                score=score,
                model=self.model,
            )
            return FolderActionResponse.decision(
                action, reason=f"logprob:score={score:.2f}"
            )
        except Exception as exc:
            log.warning(f"Logprob folder advise failed: {exc}")
            return FolderActionResponse.decision(
                request.rule_hint or FolderAction.DISAGGREGATE, reason="logprob:error"
            )

    def ensure_available(self) -> bool:
        """Check the endpoint serves the configured model."""
        try:
            headers = {"X-Caller-Token": self.caller_token}
            with httpx.Client(timeout=10.0, headers=headers) as client:
                resp = client.get(f"{self.url}/v1/models")
                resp.raise_for_status()
                model_ids = [
                    m.get("id")
                    for m in resp.json().get("data", [])
                    if isinstance(m, dict)
                ]
                if self.model in model_ids or any(
                    mid.endswith(f":{self.model}") for mid in model_ids
                ):
                    log.info(f"Logprob endpoint OK at {self.url}, model: {self.model}")
                    return True
                log.warning(f"logprob: model '{self.model}' not served at {self.url}")
                return False
        except Exception as exc:
            log.debug(f"logprob: endpoint check failed for {self.url}: {exc}")
            return False
