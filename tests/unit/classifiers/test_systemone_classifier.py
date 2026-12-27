"""Unit tests for System One classifier."""

import json

import pytest
import httpx
import respx
from app.classifiers.systemone import SystemOneClassifier
from app.categories import UNKNOWN_CATEGORY


@pytest.fixture
def classifier():
    """Create a SystemOneClassifier instance for testing."""
    return SystemOneClassifier(
        url="http://test-router:8090",
        model="kev-4b",
        caller_token="test-sorter",
        max_concurrency=2,
        timeout=30.0,
    )


@pytest.mark.asyncio
async def test_classify_invoice_pdf_uses_two_tree_passes(classifier):
    """Root and child probabilities are compared only inside their own request."""
    async with respx.mock:
        route = respx.post("http://test-router:8090/v1/systemone")
        route.mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "model": "kev-4b",
                        "answers": {
                            "category": {
                                "type": "score",
                                "legend": {
                                    "0": "Backups",
                                    "1": "Documents",
                                    "2": "Media",
                                    "3": "Software",
                                    "4": "System",
                                    "5": "Unknown",
                                },
                                "probabilities": {
                                    "0": 0.01,
                                    "1": 0.90,
                                    "2": 0.02,
                                    "3": 0.03,
                                    "4": 0.02,
                                    "5": 0.02,
                                },
                                "confidence": 0.70,
                            }
                        },
                        "usage": {"input_tokens": 50, "output_tokens": 0},
                    },
                ),
                httpx.Response(
                    200,
                    json={
                        "model": "kev-4b",
                        "answers": {
                            "category": {
                                "type": "score",
                                "legend": {
                                    "0": "Documents/Finance",
                                    "1": "Documents/Health",
                                    "2": "Documents/Legal",
                                    "3": "Documents/Other",
                                    "4": "Documents/Receipts",
                                    "5": "Documents/Taxes",
                                },
                                "probabilities": {
                                    "0": 0.91,
                                    "1": 0.01,
                                    "2": 0.02,
                                    "3": 0.03,
                                    "4": 0.02,
                                    "5": 0.01,
                                },
                                "confidence": 0.80,
                            }
                        },
                        "usage": {"input_tokens": 60, "output_tokens": 0},
                    },
                ),
            ]
        )

        response = await classifier.classify(
            name="invoice_2024.pdf",
            rel_path="/Backups/2024/Documents/invoice_2024.pdf",
            mime="application/pdf",
            sample="Tax invoice for consulting services",
            hint={"source_path": "/Backups/2024/Documents/invoice_2024.pdf"},
        )

        assert not response.failed
        assert str(response.path) == "Documents/Finance"
        assert response.metrics["passes"] == 2
        assert response.metrics["probability"] == 0.91
        assert response.metrics["confidence"] == 0.80
        requests = [json.loads(call.request.content) for call in route.calls]
        criteria = [
            request["questions"]["category"]["criteria"] for request in requests
        ]
        assert criteria == [
            ["Backups", "Documents", "Media", "Software", "System", "Unknown"],
            [
                "Documents/Finance",
                "Documents/Health",
                "Documents/Legal",
                "Documents/Other",
                "Documents/Receipts",
                "Documents/Taxes",
            ],
        ]


@pytest.mark.asyncio
async def test_classify_error_response(classifier):
    """Test handling of error response from System One."""
    async with respx.mock:
        respx.post("http://test-router:8090/v1/systemone").mock(
            return_value=httpx.Response(
                200, json={"error": "'kev-4b' is not a decision model"}
            )
        )

        response = await classifier.classify(
            name="test.txt",
            rel_path="/test.txt",
            mime="text/plain",
            sample="test content",
            hint=None,
        )

        assert response.failed
        assert response.path == UNKNOWN_CATEGORY
        assert "not a decision model" in response.metrics["error"]


@pytest.mark.asyncio
async def test_classify_no_probabilities(classifier):
    """Test handling of response with no probabilities."""
    async with respx.mock:
        respx.post("http://test-router:8090/v1/systemone").mock(
            return_value=httpx.Response(
                200,
                json={
                    "model": "kev-4b",
                    "answers": {},
                    "usage": {"input_tokens": 50, "output_tokens": 0},
                },
            )
        )

        response = await classifier.classify(
            name="test.txt",
            rel_path="/test.txt",
            mime="text/plain",
            sample="test",
            hint=None,
        )

        assert response.failed
        assert response.path == UNKNOWN_CATEGORY


@pytest.mark.asyncio
async def test_advise_folder_action_keep(classifier):
    """Test folder action advice for a structured folder."""
    from app.folder_action import FolderAction, FolderActionRequest

    async with respx.mock:
        respx.post("http://test-router:8090/v1/systemone").mock(
            return_value=httpx.Response(
                200,
                json={
                    "answers": {
                        "action": {
                            "type": "score",
                            "legend": {
                                "0": "keep",
                                "1": "keep_except",
                                "2": "disaggregate",
                            },
                            "probabilities": {"0": 0.85, "1": 0.10, "2": 0.05},
                            "confidence": 0.75,
                        }
                    },
                    "usage": {"input_tokens": 80, "output_tokens": 0},
                },
            )
        )

        request = FolderActionRequest(
            folder_path="/Backups/ProjectA",
            folder_name="ProjectA",
            children=[
                {"name": "src", "type": "dir"},
                {"name": "package.json", "type": "file", "mime": "application/json"},
            ],
            total_files=42,
            rule_hint=None,
        )

        response = classifier.advise_folder_action(request)

        assert response.is_final
        assert response.action == FolderAction.KEEP


def test_ensure_available_success():
    """Test ensure_available with successful model check."""
    classifier = SystemOneClassifier(
        url="http://test-router:8090", model="kev-4b", caller_token="test"
    )

    with respx.mock:
        respx.get("http://test-router:8090/v1/models").mock(
            return_value=httpx.Response(
                200, json={"data": [{"id": "kev-4b"}, {"id": "gpt-oss:20b"}]}
            )
        )

        assert classifier.ensure_available() is True


def test_ensure_available_model_not_found():
    """Test ensure_available when model is not listed."""
    classifier = SystemOneClassifier(
        url="http://test-router:8090", model="nonexistent-model", caller_token="test"
    )

    with respx.mock:
        respx.get("http://test-router:8090/v1/models").mock(
            return_value=httpx.Response(200, json={"data": [{"id": "kev-4b"}]})
        )

        assert classifier.ensure_available() is False


def test_build_category_criteria():
    """Test building criteria list from configured categories."""
    classifier = SystemOneClassifier(
        url="http://test-router:8090", model="kev-4b", caller_token="test"
    )

    criteria = classifier._build_category_criteria()

    # Should have categories from categories.csv
    # Note: depends on config.categories being properly initialized
    assert len(criteria) > 0
    assert all(isinstance(c, str) for c in criteria)
    assert len(set(criteria)) == len(criteria)  # No duplicates
