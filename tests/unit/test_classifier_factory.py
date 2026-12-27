from dataclasses import replace

import pytest

from app.classifier_factory import build_classifier
from app.classifiers import (
    LogprobClassifier,
    MultiplexedClassifier,
    SystemOneClassifier,
)
from app.config import AppConfig
from app.exceptions import ConfigurationError


BASE = AppConfig.from_env()


def test_build_classifier_manual_does_not_require_model():
    cfg = replace(BASE, CLASSIFIER_KIND="manual")
    classifier = build_classifier(cfg, model="")
    assert classifier is not None


def test_build_classifier_uses_global_model_override():
    cfg = replace(
        BASE,
        CLASSIFIER_KIND="systemone",
        SYSTEMONE_URL=["http://router|1|default-model"],
    )
    classifier = build_classifier(cfg, model="explicit-model")
    assert isinstance(classifier, SystemOneClassifier)
    assert classifier.model == "explicit-model"


def test_build_classifier_logprob_uses_endpoint_model():
    cfg = replace(
        BASE,
        CLASSIFIER_KIND="logprob",
        LOGPROB_URL=["http://router|2|warm-model"],
    )
    classifier = build_classifier(cfg, model="")
    assert isinstance(classifier, LogprobClassifier)
    assert classifier.model == "warm-model"


def test_build_classifier_multiplexes_all_configured_endpoints():
    cfg = replace(
        BASE,
        CLASSIFIER_KIND="logprob",
        LOGPROB_URL=[
            "http://router-a|1|model-a",
            "http://router-b|2|model-b",
        ],
    )
    classifier = build_classifier(cfg, model="")
    assert isinstance(classifier, MultiplexedClassifier)
    assert [worker.classifier.model for worker in classifier.workers] == [
        "model-a",
        "model-b",
    ]


def test_build_classifier_rejects_endpoint_without_model():
    cfg = replace(BASE, CLASSIFIER_KIND="systemone", SYSTEMONE_URL=["http://router|1|"])
    with pytest.raises(ConfigurationError):
        build_classifier(cfg, model="")
