from __future__ import annotations


class QADDownloaderError(Exception):
    """Base exception for QAD downloader failures."""


class QADSessionError(QADDownloaderError):
    """Raised when the shared browser session cannot be created or used."""


class QADLoginError(QADDownloaderError):
    """Raised when shared QAD login fails."""


class QADFileDownloadError(QADDownloaderError):
    """Raised when downloading one QAD file fails."""
