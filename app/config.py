import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Tuple

from .categories import Categories

DEFAULT_CATEGORIES_PATH = Path(__file__).resolve().parent / "data" / "categories.csv"


@dataclass
class AppConfig:
    # File Processing
    MAX_CONTENT_PEEK: int = 1024
    DB_BATCH_SIZE: int = 500
    RELINK_WITH_REFLINK: bool = True
    STRIP_DIRS: List[str] = field(default_factory=list)

    # Workers
    SCAN_WORKERS: int = 4
    HASH_WORKERS: int = 4
    MOVE_WORKERS: int = 2
    PREVIEW_WORKERS: int = (
        1  # For OCR and text extraction - no concurrency to prevent OOM
    )
    OCR_TIMEOUT_SECONDS: int = 30

    # Ollama
    OLLAMA_URL: List[str] = field(default_factory=list)
    OLLAMA_WORKERS: int = 4
    OLLAMA_TIMEOUT: int = 120
    OLLAMA_RETRIES: int = 3
    OLLAMA_BACKOFF: float = 1.5
    OLLAMA_THROTTLE_SECONDS: float = 0.0

    # System One (decision models)
    SYSTEMONE_URL: List[str] = field(default_factory=list)
    SYSTEMONE_CALLER: str = "file-sorter"
    SYSTEMONE_WORKERS: int = 4
    SYSTEMONE_RATE_LIMIT: float = 0.0  # Requests per second (0 = unlimited)
    SYSTEMONE_BURST: int = 10  # Maximum burst size for token bucket

    # Logprob (chat models read as single-token label probabilities)
    LOGPROB_URL: List[str] = field(default_factory=list)
    LOGPROB_CALLER: str = "file-sorter"
    LOGPROB_WORKERS: int = 4
    LOGPROB_RATE_LIMIT: float = 0.0  # Requests per second (0 = unlimited)
    LOGPROB_BURST: int = 10  # Maximum burst size for token bucket

    # Paths
    DB_PATH: str = "/work/catalog.sqlite"
    MAIN_TARGET: str = "/target"
    REPORT_DIR: str = "/target/_reports"
    SOURCES: List[str] = field(default_factory=list)
    SOURCE_WRAPPER_REGEX: str = "src\\d+"

    # Classification
    CLASSIFIER_KIND: str = "ollama"
    CLASSIFIER_MODEL: str = ""
    CATEGORIES_PATH: str = field(default_factory=lambda: str(DEFAULT_CATEGORIES_PATH))
    categories: Categories = field(init=False, repr=False)
    # Logging / misc
    VLOG: bool = False
    LOG_LEVEL: str = "INFO"
    MODE: str = "all"

    def __post_init__(self):
        if self.STRIP_DIRS is None:
            self.STRIP_DIRS = []
        if self.SOURCES is None or not self.SOURCES:
            raise ValueError(
                "SOURCES must be configured and non-empty. Set SOURCES environment variable or ensure it's passed to config."
            )
        if self.CLASSIFIER_KIND == "ollama" and not self.OLLAMA_URL:
            raise ValueError(
                "OLLAMA_URL must be configured for ollama classifier. Set OLLAMA_URL or CLASSIFIER=systemone|manual."
            )
        if self.CLASSIFIER_KIND == "systemone" and not self.SYSTEMONE_URL:
            raise ValueError(
                "SYSTEMONE_URL must be configured for systemone classifier. Set SYSTEMONE_URL or CLASSIFIER=ollama|manual."
            )
        if self.CLASSIFIER_KIND == "logprob" and not self.LOGPROB_URL:
            raise ValueError(
                "LOGPROB_URL must be configured for logprob classifier. Set LOGPROB_URL or CLASSIFIER=ollama|systemone|manual."
            )
        path = Path(self.CATEGORIES_PATH)
        if not path.is_file():
            raise FileNotFoundError(f"Categories file not found: {path}")
        self.categories = Categories.from_source(path)

    @classmethod
    def from_env(cls) -> "AppConfig":
        """Create configuration from environment variables"""
        raw_url_value = os.getenv("OLLAMA_URL", "")
        raw_urls = [u.strip() for u in raw_url_value.split(",") if u.strip()]

        raw_systemone_value = os.getenv("SYSTEMONE_URL", "")
        raw_systemone_urls = [
            u.strip() for u in raw_systemone_value.split(",") if u.strip()
        ]

        raw_logprob_value = os.getenv("LOGPROB_URL", "")
        raw_logprob_urls = [
            u.strip() for u in raw_logprob_value.split(",") if u.strip()
        ]

        classifier_kind = os.getenv("CLASSIFIER", "ollama").lower()
        if classifier_kind == "ollama" and not raw_urls:
            raise ValueError(
                "OLLAMA_URL is required unless CLASSIFIER=systemone|logprob|manual"
            )
        if classifier_kind == "systemone" and not raw_systemone_urls:
            raise ValueError(
                "SYSTEMONE_URL is required unless CLASSIFIER=ollama|logprob|manual"
            )
        if classifier_kind == "logprob" and not raw_logprob_urls:
            raise ValueError(
                "LOGPROB_URL is required unless CLASSIFIER=ollama|systemone|manual"
            )

        return cls(
            MAX_CONTENT_PEEK=int(os.getenv("MAX_CONTENT_PEEK", "1024")),
            DB_BATCH_SIZE=int(os.getenv("DB_BATCH_SIZE", "500")),
            RELINK_WITH_REFLINK=os.getenv("RELINK_WITH_REFLINK", "true").lower()
            == "true",
            STRIP_DIRS=[
                d.strip() for d in os.getenv("STRIP_DIRS", "").split(",") if d.strip()
            ],
            SCAN_WORKERS=int(os.getenv("SCAN_WORKERS", "4")),
            HASH_WORKERS=int(os.getenv("HASH_WORKERS", "4")),
            MOVE_WORKERS=int(os.getenv("MOVE_WORKERS", "2")),
            PREVIEW_WORKERS=int(os.getenv("PREVIEW_WORKERS", "1")),
            OCR_TIMEOUT_SECONDS=int(os.getenv("OCR_TIMEOUT_SECONDS", "30")),
            VLOG=os.getenv("VLOG", "").lower() in ("1", "true", "yes", "on"),
            LOG_LEVEL=os.getenv("LOG_LEVEL", "INFO").upper(),
            MODE=os.getenv("MODE", "all").lower(),
            OLLAMA_URL=raw_urls,
            OLLAMA_WORKERS=int(os.getenv("OLLAMA_WORKERS", "4")),
            OLLAMA_TIMEOUT=int(os.getenv("OLLAMA_TIMEOUT", "120")),
            OLLAMA_RETRIES=int(os.getenv("OLLAMA_RETRIES", "3")),
            OLLAMA_BACKOFF=float(os.getenv("OLLAMA_BACKOFF", "1.5")),
            OLLAMA_THROTTLE_SECONDS=float(os.getenv("OLLAMA_THROTTLE_SECONDS", "0")),
            SYSTEMONE_URL=raw_systemone_urls,
            SYSTEMONE_CALLER=os.getenv("SYSTEMONE_CALLER", "file-sorter"),
            SYSTEMONE_WORKERS=int(os.getenv("SYSTEMONE_WORKERS", "4")),
            SYSTEMONE_RATE_LIMIT=float(os.getenv("SYSTEMONE_RATE_LIMIT", "0")),
            SYSTEMONE_BURST=int(os.getenv("SYSTEMONE_BURST", "10")),
            LOGPROB_URL=raw_logprob_urls,
            LOGPROB_CALLER=os.getenv("LOGPROB_CALLER", "file-sorter"),
            LOGPROB_WORKERS=int(os.getenv("LOGPROB_WORKERS", "4")),
            LOGPROB_RATE_LIMIT=float(os.getenv("LOGPROB_RATE_LIMIT", "0")),
            LOGPROB_BURST=int(os.getenv("LOGPROB_BURST", "10")),
            DB_PATH=os.getenv("DB_PATH", "/work/catalog.sqlite"),
            MAIN_TARGET=os.getenv("MAIN_TARGET", "/target"),
            REPORT_DIR=os.getenv("REPORT_DIR", "/target/_reports"),
            SOURCES=[s for s in os.getenv("SOURCES", "/sources/src1").split(",") if s],
            SOURCE_WRAPPER_REGEX=os.getenv("SOURCE_WRAPPER_REGEX", "src\\d+"),
            CLASSIFIER_KIND=classifier_kind,
            CLASSIFIER_MODEL=os.getenv("CLASSIFIER_MODEL", "").strip(),
            CATEGORIES_PATH=os.getenv("CATEGORIES_PATH", str(DEFAULT_CATEGORIES_PATH)),
        )

    @staticmethod
    def _parse_classifier_endpoints(
        raw: List[str],
        env_name: str,
    ) -> List[Tuple[str, int, str]]:
        """Parse url|workers|model endpoint entries."""
        endpoints: List[Tuple[str, int, str]] = []
        for entry in raw or []:
            entry = entry.strip()
            if not entry:
                continue
            parts = entry.split("|")
            if len(parts) > 3:
                raise ValueError(
                    f"Invalid classifier endpoint entry: {entry!r}; expected url|workers|model"
                )
            url = parts[0].strip()
            if not url:
                raise ValueError(f"Classifier endpoint URL is empty: {entry!r}")
            if len(parts) < 3:
                raise ValueError(
                    f"Invalid classifier endpoint entry: {entry!r}; expected url|workers|model"
                )
            try:
                workers = max(1, int(parts[1].strip()))
            except ValueError:
                raise ValueError(f"Invalid worker count in {env_name} entry: {entry!r}")
            model = parts[2].strip()
            endpoints.append((url, workers, model))
        return endpoints

    def ollama_endpoints(self) -> List[Tuple[str, int, str]]:
        """Parse OLLAMA_URL entries into (url, workers, model) tuples."""
        return self._parse_classifier_endpoints(self.OLLAMA_URL, "OLLAMA_URL")

    def systemone_endpoints(self) -> List[Tuple[str, int, str]]:
        """Parse SYSTEMONE_URL entries into (url, workers, model) tuples."""
        return self._parse_classifier_endpoints(self.SYSTEMONE_URL, "SYSTEMONE_URL")

    def logprob_endpoints(self) -> List[Tuple[str, int, str]]:
        """Parse LOGPROB_URL entries into (url, workers, model) tuples."""
        return self._parse_classifier_endpoints(self.LOGPROB_URL, "LOGPROB_URL")


# Global config instance
config = AppConfig.from_env()
