from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class DownloadConfig:
    file_key: str
    dest_filename: str
    dest_dir: str
    source_type: str
    enabled: bool
    host: str
    port: int | None
    username: str
    password_env: str
    remote_path: str
    filename_pattern: str
    timeout_seconds: int
    options: dict[str, str] = field(default_factory=dict)


@dataclass
class DownloadResult:
    file_key: str
    dest_filename: str
    status: str
    source_type: str
    dest_path: str
    size_bytes: int | None
    sha256: str | None
    duration_seconds: float
    error: str | None = None
    note: str | None = None


@dataclass
class DownloadSummary:
    month: str
    download_timestamp: str
    results: list[DownloadResult]
    overall_status: str
    download_log_path: str


class BaseDownloader(ABC):
    def __init__(self, config: DownloadConfig):
        self.config = config

    def _get_password(self) -> str:
        """
        Read password from environment variable named in config.password_env.
        Never accept a hardcoded password.
        """
        env_var = self.config.password_env
        if not env_var:
            raise ValueError(
                f"No password_env configured for {self.config.file_key}. "
                f"Set password_env to the name of an environment variable "
                f"that holds the password."
            )
        password = os.environ.get(env_var)
        if not password:
            raise EnvironmentError(
                f"Environment variable '{env_var}' is not set or is empty. "
                f"Set it in your system environment before running the pipeline.\n"
                f"Windows:  set {env_var}=yourpassword\n"
                f"Mac/Linux: export {env_var}=yourpassword"
            )
        return password

    def _ensure_dest_dir(self):
        os.makedirs(self.config.dest_dir, exist_ok=True)

    def _dest_path(self) -> str:
        return os.path.join(self.config.dest_dir, self.config.dest_filename)

    @abstractmethod
    def download(self) -> DownloadResult:
        """Download the file and return a DownloadResult."""
