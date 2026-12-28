import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path


@dataclass
class Settings:
    data_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("RESEARCHSHELF_DATA_DIR", "./data"))
    )
    token_ttl_days: int = field(
        default_factory=lambda: int(os.environ.get("RESEARCHSHELF_TOKEN_TTL_DAYS", "30"))
    )
    crossref_enabled: bool = field(
        default_factory=lambda: os.environ.get("RESEARCHSHELF_CROSSREF", "1") != "0"
    )
    crossref_timeout: float = field(
        default_factory=lambda: float(os.environ.get("RESEARCHSHELF_CROSSREF_TIMEOUT", "10"))
    )
    host: str = field(
        default_factory=lambda: os.environ.get("RESEARCHSHELF_HOST", "0.0.0.0")
    )
    port: int = field(
        default_factory=lambda: int(os.environ.get("RESEARCHSHELF_PORT", "8340"))
    )
    # Off where something else decides which version runs (a cluster, a
    # package manager).
    self_upgrade: bool = field(
        default_factory=lambda: os.environ.get("RESEARCHSHELF_SELF_UPGRADE", "1") != "0"
    )

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'researchshelf.db'}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
