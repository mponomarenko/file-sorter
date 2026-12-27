from __future__ import annotations


from .classifiers import (
    Classifier,
    LogprobClassifier,
    MultiplexedClassifier,
    OllamaClassifier,
    RulesClassifier,
    SystemOneClassifier,
)
from .config import AppConfig
from .exceptions import ConfigurationError


def build_classifier(
    cfg: AppConfig,
    model: str,
    classifier_factory=OllamaClassifier,
    rules_engine: RulesClassifier | None = None,
) -> Classifier | None:
    """Build all configured endpoints, optionally as one multiplexed classifier."""
    rules = rules_engine if rules_engine is not None else RulesClassifier()
    kind = cfg.CLASSIFIER_KIND.lower()

    if kind == "manual":
        return rules

    if kind == "systemone":
        classifiers = _build_classifiers(
            cfg.systemone_endpoints(),
            model,
            lambda url, workers, resolved_model: SystemOneClassifier(
                url=url,
                model=resolved_model,
                caller_token=cfg.SYSTEMONE_CALLER,
                max_concurrency=workers,
                rate_limit=cfg.SYSTEMONE_RATE_LIMIT
                if cfg.SYSTEMONE_RATE_LIMIT > 0
                else None,
                burst=cfg.SYSTEMONE_BURST,
            ),
        )
    elif kind == "logprob":
        classifiers = _build_classifiers(
            cfg.logprob_endpoints(),
            model,
            lambda url, workers, resolved_model: LogprobClassifier(
                url=url,
                model=resolved_model,
                caller_token=cfg.LOGPROB_CALLER,
                max_concurrency=workers,
                rate_limit=cfg.LOGPROB_RATE_LIMIT
                if cfg.LOGPROB_RATE_LIMIT > 0
                else None,
                burst=cfg.LOGPROB_BURST,
            ),
        )
    else:
        classifiers = _build_classifiers(
            cfg.ollama_endpoints(),
            model,
            lambda url, workers, resolved_model: classifier_factory(
                url=url, model=resolved_model, max_concurrency=workers
            ),
        )

    if not classifiers:
        return None
    if len(classifiers) == 1:
        return classifiers[0]
    return MultiplexedClassifier(classifiers)


def _build_classifiers(
    endpoints: list[tuple[str, int, str]],
    model: str,
    factory,
) -> list[Classifier]:
    classifiers: list[Classifier] = []
    seen_urls: set[str] = set()
    for url, configured_workers, configured_model in endpoints:
        if url in seen_urls:
            continue
        seen_urls.add(url)
        resolved_model = model or configured_model
        if not model and not configured_model:
            raise ConfigurationError("No classifier model configured")
        classifiers.append(factory(url, configured_workers, resolved_model))
    return classifiers
