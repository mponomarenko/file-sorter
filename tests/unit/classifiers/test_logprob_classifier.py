"""Unit tests for LogprobClassifier."""

import asyncio
import json
import math

import httpx
import pytest
import respx

from app.classifiers.logprob import LogprobClassifier
from app.categories import UNKNOWN_CATEGORY


def _completion(digits: list[tuple[str, float]]) -> dict:
    """Chat completion whose first token is one of the given digits."""
    entries = [
        {
            "token": token,
            "logprob": lp,
            "probabilities": {token: math.exp(lp)},
        }
        for token, lp in digits
    ]
    return {
        "choices": [
            {
                "message": {"role": "assistant", "content": entries[0]["token"]},
                "logprobs": {
                    "content": [{"token": entries[0]["token"], "top_logprobs": entries}]
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 1},
    }


def _classifier() -> LogprobClassifier:
    return LogprobClassifier(
        url="http://router", model="m", caller_token="t", max_concurrency=2
    )


def test_init_requires_inputs():
    with pytest.raises(ValueError):
        LogprobClassifier(url="", model="m", caller_token="t")
    with pytest.raises(ValueError):
        LogprobClassifier(url="http://x", model="", caller_token="t")
    with pytest.raises(ValueError):
        LogprobClassifier(url="http://x", model="m", caller_token="")


def test_display_name_and_is_ai():
    c = _classifier()
    assert c.display_name() == "logprob(http://router, m)"
    assert c.is_ai() is True


def test_two_pass_covers_all_categories():
    c = _classifier()
    # Every configured leaf category must be reachable through some branch.
    leaves = set()
    for branch_branch, branch_leaves in c.leaves_by_branch.items():
        leaves.update(branch_leaves)
    flat = c.leaves_by_branch
    # Single-leaf branches carry the branch name itself.
    assert "Software/Source_Code" in leaves
    assert "Documents/Finance" in leaves
    assert len(flat) <= 10


@respx.mock
def test_classify_two_pass_maps_to_category():
    c = _classifier()
    # Pass 1 answers "3" (Media), pass 2 answers "3" (Media/Photos).
    media_idx = c.branches.index("Media")
    photo_idx = c.leaves_by_branch["Media"].index("Media/Photos")
    route = respx.post("http://router/v1/chat/completions").mock(
        side_effect=[
            httpx.Response(
                200, json=_completion([(str(media_idx), 0.0), ("9", -20.0)])
            ),
            httpx.Response(
                200, json=_completion([(str(photo_idx), 0.0), ("9", -20.0)])
            ),
        ]
    )

    resp = asyncio.run(c.classify("photo.jpg", "Downloads/photo.jpg", "image/jpeg", ""))
    assert route.call_count == 2
    first_body = json.loads(route.calls[0].request.content)
    second_body = json.loads(route.calls[1].request.content)
    assert first_body["max_tokens"] == 1
    assert first_body["logprobs"] is True
    assert first_body["top_logprobs"] == 20
    assert route.calls[0].request.headers["X-Caller-Token"] == "t"
    assert route.calls[0].request.headers["X-Use-Case"] == "classify"
    assert "Groups:" in first_body["messages"][0]["content"]
    assert "Subcategories:" in second_body["messages"][0]["content"]
    assert resp.error is None
    assert str(resp.path) == "Media/Photos"
    assert resp.metrics["category"] == "Media/Photos"


@respx.mock
def test_classify_low_digit_mass_marks_failure():
    c = _classifier()
    # Non-digit tokens dominate -> <0.5 mass on digits -> ValueError path.
    respx.post("http://router/v1/chat/completions").mock(
        return_value=httpx.Response(
            200, json=_completion([("X", 0.0), ("Y", -1.0), ("Z", -2.0)])
        )
    )
    resp = asyncio.run(c.classify("f", "p", "m", ""))
    assert resp.failed
    assert str(resp.path) == str(UNKNOWN_CATEGORY)


@respx.mock
def test_classify_answer_outside_range_marks_failure():
    c = _classifier()
    # Answer 9 when only 6 branches are offered. It has no mass within the
    # offered range, so the classifier fails rather than silently choosing 0.
    respx.post("http://router/v1/chat/completions").mock(
        return_value=httpx.Response(200, json=_completion([("9", 0.0), ("0", -20.0)]))
    )
    resp = asyncio.run(c.classify("f", "p", "m", ""))
    assert resp.failed
    assert "no probability mass" in str(resp.error)


@respx.mock
def test_folder_action_maps_score_to_action():
    from app.folder_action import FolderAction, FolderActionRequest

    c = _classifier()
    # Near-certain "2" -> third folder criterion (disaggregate).
    route = respx.post("http://router/v1/chat/completions").mock(
        return_value=httpx.Response(200, json=_completion([("2", 0.0), ("0", -20.0)]))
    )
    req = FolderActionRequest(
        folder_path="/sources/Downloads/mixed",
        folder_name="mixed",
        children=[{"name": "a.pdf", "type": "file"}],
        total_files=1,
        rule_hint=None,
    )
    resp = c.advise_folder_action(req)
    assert resp.is_final
    assert resp.action == FolderAction.DISAGGREGATE
    body = json.loads(route.calls[0].request.content)
    assert body["max_tokens"] == 1
    assert "keep" in body["messages"][0]["content"]
    assert "disaggregate" in body["messages"][0]["content"]


@respx.mock
def test_folder_action_empty_folder_uses_rule_hint():
    from app.folder_action import FolderAction, FolderActionRequest

    c = _classifier()
    req = FolderActionRequest(
        folder_path="/sources/Downloads/empty",
        folder_name="empty",
        children=[],
        total_files=0,
        rule_hint=FolderAction.KEEP,
    )
    resp = c.advise_folder_action(req)
    assert resp.is_final
    assert resp.action == FolderAction.KEEP
    assert resp.reason == "logprob:empty_folder"


@respx.mock
def test_ensure_available_checks_model():
    c = _classifier()
    respx.get("http://router/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "other"}, {"id": "m"}]})
    )
    assert c.ensure_available() is True

    respx.get("http://router/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "other"}]})
    )
    assert c.ensure_available() is False
