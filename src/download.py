from __future__ import annotations

import json
import os
import sys
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# Support direct execution: python src/download.py
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.utils import ensure_dir, setup_logger, sha256_file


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


class ManualDownloader(BaseDownloader):
    """
    No-op downloader. Used when source_type = 'manual'.
    Checks if the file already exists in raw_temp and reports its status.
    """

    def download(self) -> DownloadResult:
        t0 = time.time()
        dest = self._dest_path()
        if os.path.exists(dest):
            sha = sha256_file(dest)
            size = os.path.getsize(dest)
            return DownloadResult(
                file_key=self.config.file_key,
                dest_filename=self.config.dest_filename,
                status="skipped_manual",
                source_type="manual",
                dest_path=dest,
                size_bytes=size,
                sha256=sha,
                duration_seconds=round(time.time() - t0, 3),
                note="File already present in raw_temp. Manual placement confirmed.",
            )

        return DownloadResult(
            file_key=self.config.file_key,
            dest_filename=self.config.dest_filename,
            status="skipped_manual",
            source_type="manual",
            dest_path=dest,
            size_bytes=None,
            sha256=None,
            duration_seconds=round(time.time() - t0, 3),
            note=(
                f"File not found in raw_temp. Manual action required:\n"
                f"  Copy {self.config.dest_filename} to:\n"
                f"  {self.config.dest_dir}"
            ),
        )


class QADPlaywrightDownloader(BaseDownloader):
    """
    Downloads a file from the QAD web UI using Playwright browser automation.

    STUB - requires implementation
    To implement:
      1. Install playwright and browser binaries.
      2. Add login + navigation flow for your QAD environment.
      3. Trigger the export and save to self._dest_path().
      4. Validate download completeness and hash.

    Typical config in Download Sources:
      source_type:      qad_playwright
      host:             QAD web portal URL (e.g. https://qad.company.com)
      username:         QAD username
      password_env:     env var containing password
      remote_path:      optional report route/path inside QAD UI
      filename_pattern: optional UI export name pattern
    """

    def download(self) -> DownloadResult:
        t0 = time.time()
        self._ensure_dest_dir()
        dest = self._dest_path()

        try:
            _password = self._get_password()

            # TODO: Implement browser automation with Playwright.
            # Suggested skeleton:
            # from playwright.sync_api import sync_playwright
            # with sync_playwright() as p:
            #     browser = p.chromium.launch(headless=True)
            #     page = browser.new_page()
            #     page.goto(self.config.host, timeout=self.config.timeout_seconds * 1000)
            #     # Fill username/password, navigate to export page, trigger download,
            #     # and save file to `dest`.
            #     browser.close()

            raise NotImplementedError(
                f"QADPlaywrightDownloader is a stub. To enable browser-based QAD "
                f"download for '{self.config.file_key}':\n"
                f"  1. Open src/download.py\n"
                f"  2. Find QADPlaywrightDownloader.download()\n"
                f"  3. Implement the Playwright login and export steps in the TODO block\n"
                f"  4. Set source_type=qad_playwright and enabled=true in "
                f"config/settings.xlsx Download Sources"
            )

        except NotImplementedError:
            raise
        except Exception as e:
            return DownloadResult(
                file_key=self.config.file_key,
                dest_filename=self.config.dest_filename,
                status="failed",
                source_type="qad_playwright",
                dest_path=dest,
                size_bytes=None,
                sha256=None,
                duration_seconds=round(time.time() - t0, 3),
                error=str(e),
            )


class SFTPDownloader(BaseDownloader):
    """
    Downloads a file from a remote SFTP/SSH server using paramiko.

    STUB - requires implementation
    The connection and download logic is stubbed with TODO markers.
    To implement:
      1. Install paramiko: already in requirements.txt
      2. Fill in the TODO sections below
      3. Test with: python src/download.py --month 2025-01 --file revenue

    Config required in settings.xlsx Download Sources:
      host:            SFTP server hostname (e.g. sftp.qad-exports.com)
      port:            22
      username:        your SFTP username
      password_env:    name of env var holding password (e.g. QAD_SFTP_PASSWORD)
      remote_path:     full path to file OR directory on the server
                       e.g. /exports/monthly/revenue.xlsx
                       OR   /exports/monthly/   (if using filename_pattern)
      filename_pattern: optional glob pattern if remote_path is a directory
                        e.g. revenue_2025*.xlsx (will pick the latest match)
    """

    def download(self) -> DownloadResult:
        t0 = time.time()
        self._ensure_dest_dir()
        dest = self._dest_path()

        try:
            _password = self._get_password()

            # TODO: Implement SFTP connection and download
            # Reference implementation below - uncomment and adapt:
            #
            # import fnmatch
            # import paramiko
            #
            # transport = paramiko.Transport((self.config.host, self.config.port or 22))
            # transport.connect(username=self.config.username, password=_password)
            # sftp = paramiko.SFTPClient.from_transport(transport)
            #
            # # If remote_path is a directory and filename_pattern is set,
            # # list the directory and find the latest matching file.
            # if self.config.filename_pattern:
            #     files = sftp.listdir(self.config.remote_path)
            #     matches = fnmatch.filter(files, self.config.filename_pattern)
            #     if not matches:
            #         raise FileNotFoundError(
            #             f"No files matching '{self.config.filename_pattern}' "
            #             f"in {self.config.remote_path}"
            #         )
            #     latest = sorted(matches)[-1]
            #     remote_file = f"{self.config.remote_path.rstrip('/')}/{latest}"
            # else:
            #     remote_file = self.config.remote_path
            #
            # sftp.get(remote_file, dest)
            # sftp.close()
            # transport.close()

            raise NotImplementedError(
                f"SFTPDownloader is a stub. To enable SFTP download for "
                f"'{self.config.file_key}':\n"
                f"  1. Open src/download.py\n"
                f"  2. Find the SFTPDownloader.download() method\n"
                f"  3. Uncomment and adapt the paramiko code in the TODO block\n"
                f"  4. Set enabled=true and fill in host/port/username/password_env/"
                f"remote_path in the Download Sources sheet of config/settings.xlsx"
            )

        except NotImplementedError:
            raise
        except Exception as e:
            return DownloadResult(
                file_key=self.config.file_key,
                dest_filename=self.config.dest_filename,
                status="failed",
                source_type="sftp",
                dest_path=dest,
                size_bytes=None,
                sha256=None,
                duration_seconds=round(time.time() - t0, 3),
                error=str(e),
            )


class HTTPDownloader(BaseDownloader):
    """
    Downloads a file via HTTP GET or a REST API endpoint using requests.

    STUB - requires implementation
    To implement:
      1. requests is already in requirements.txt
      2. Fill in the TODO section below
      3. For APIs that require auth tokens or custom headers, add those in the TODO block

    Config required in settings.xlsx Download Sources:
      host:          base URL (e.g. https://api.qad.com)
      remote_path:   endpoint path (e.g. /v2/exports/revenue?month=2025-01)
      username:      API username or client_id (if required)
      password_env:  env var holding API password, key, or bearer token
      port:          usually 443 for HTTPS, leave blank to use URL default
      filename_pattern: not used for HTTP - dest_filename is always used

    For Bearer token auth, store the full token in the env var and
    add header: Authorization: Bearer {token} in the TODO block.
    """

    def download(self) -> DownloadResult:
        t0 = time.time()
        self._ensure_dest_dir()
        dest = self._dest_path()

        try:
            # TODO: Implement HTTP download
            # Reference implementation below - uncomment and adapt:
            #
            # import requests
            #
            # # Build URL
            # base = self.config.host.rstrip('/')
            # path = self.config.remote_path.lstrip('/')
            # url = f"{base}/{path}"
            #
            # # Auth - choose ONE of these patterns:
            #
            # # Pattern A: Basic auth
            # password = self._get_password()
            # auth = (self.config.username, password)
            # response = requests.get(url, auth=auth,
            #                         timeout=self.config.timeout_seconds,
            #                         stream=True)
            #
            # # Pattern B: Bearer token
            # token = self._get_password()
            # headers = {"Authorization": f"Bearer {token}"}
            # response = requests.get(url, headers=headers,
            #                         timeout=self.config.timeout_seconds,
            #                         stream=True)
            #
            # # Pattern C: API key in query param
            # api_key = self._get_password()
            # response = requests.get(url, params={"api_key": api_key},
            #                         timeout=self.config.timeout_seconds,
            #                         stream=True)
            #
            # response.raise_for_status()
            # with open(dest, "wb") as f:
            #     for chunk in response.iter_content(chunk_size=8192):
            #         f.write(chunk)

            raise NotImplementedError(
                f"HTTPDownloader is a stub. To enable HTTP download for "
                f"'{self.config.file_key}':\n"
                f"  1. Open src/download.py\n"
                f"  2. Find HTTPDownloader.download() and uncomment the TODO block\n"
                f"  3. Choose the auth pattern that matches your API\n"
                f"  4. Set enabled=true, host, remote_path, password_env in settings.xlsx"
            )

        except NotImplementedError:
            raise
        except Exception as e:
            return DownloadResult(
                file_key=self.config.file_key,
                dest_filename=self.config.dest_filename,
                status="failed",
                source_type="http",
                dest_path=dest,
                size_bytes=None,
                sha256=None,
                duration_seconds=round(time.time() - t0, 3),
                error=str(e),
            )


class SharePointDownloader(BaseDownloader):
    """
    Downloads a file from SharePoint Online using office365-rest-python-client.

    STUB - requires implementation
    To implement:
      1. office365-rest-python-client is already in requirements.txt
      2. You will need an Azure App Registration with Files.Read permissions
         OR use username/password auth (less secure, may require MFA bypass)
      3. Fill in the TODO section below

    Config required in settings.xlsx Download Sources:
      host:          SharePoint tenant URL
                     e.g. https://yourcompany.sharepoint.com
      username:      user principal name (e.g. reports@yourcompany.com)
      password_env:  env var holding the SharePoint password
      remote_path:   site-relative path to the file
                     e.g. /sites/Finance/Shared Documents/QAD Exports/revenue.xlsx
      filename_pattern: not used - remote_path must point to the exact file
    """

    def download(self) -> DownloadResult:
        t0 = time.time()
        self._ensure_dest_dir()
        dest = self._dest_path()

        try:
            # TODO: Implement SharePoint download
            # Reference implementation below - uncomment and adapt:
            #
            # from office365.runtime.auth.user_credential import UserCredential
            # from office365.sharepoint.client_context import ClientContext
            #
            # password = self._get_password()
            # ctx = ClientContext(self.config.host).with_credentials(
            #     UserCredential(self.config.username, password)
            # )
            #
            # with open(dest, "wb") as f:
            #     ctx.web.get_file_by_server_relative_url(
            #         self.config.remote_path
            #     ).download(f).execute_query()
            #
            # NOTE: If your org uses MFA, UserCredential will not work.
            # Use ClientCredential (app registration) instead:
            # from office365.runtime.auth.client_credential import ClientCredential
            # ctx = ClientContext(self.config.host).with_credentials(
            #     ClientCredential(client_id, client_secret)
            # )

            raise NotImplementedError(
                f"SharePointDownloader is a stub. To enable SharePoint download for "
                f"'{self.config.file_key}':\n"
                f"  1. Open src/download.py and find SharePointDownloader.download()\n"
                f"  2. Uncomment and adapt the TODO block\n"
                f"  3. If your org uses MFA, switch to ClientCredential (app registration)\n"
                f"  4. Set enabled=true, host, remote_path, username, password_env in settings.xlsx"
            )

        except NotImplementedError:
            raise
        except Exception as e:
            return DownloadResult(
                file_key=self.config.file_key,
                dest_filename=self.config.dest_filename,
                status="failed",
                source_type="sharepoint",
                dest_path=dest,
                size_bytes=None,
                sha256=None,
                duration_seconds=round(time.time() - t0, 3),
                error=str(e),
            )


class NetworkFolderDownloader(BaseDownloader):
    """
    Copies a file from a mapped network drive or local folder.
    This is fully implemented - no stub needed for basic usage.

    Config required in settings.xlsx Download Sources:
      remote_path:     full path to source file OR source folder
                       e.g. Z:\\QAD_Exports\\Monthly\\  (Windows network drive)
                            /mnt/qad/exports/monthly/  (Linux/Mac mount)
                            C:\\Users\\finance\\Downloads\\  (local folder)
      filename_pattern: if remote_path is a folder, use this glob pattern
                        to find the latest matching file
                        e.g. revenue_2025*.xlsx
      host, username, password_env: not used for network folders
    """

    def download(self) -> DownloadResult:
        import glob
        import shutil

        t0 = time.time()
        self._ensure_dest_dir()
        dest = self._dest_path()

        try:
            remote = self.config.remote_path

            # If remote_path is a directory, find the latest matching file.
            if os.path.isdir(remote):
                pattern = self.config.filename_pattern
                if not pattern:
                    raise ValueError(
                        f"remote_path is a directory but filename_pattern is not set "
                        f"for {self.config.file_key}. "
                        f"Set filename_pattern to a glob like 'revenue_*.xlsx'."
                    )
                matches = glob.glob(os.path.join(remote, pattern))
                if not matches:
                    raise FileNotFoundError(
                        f"No files matching '{pattern}' found in {remote}"
                    )
                source_file = sorted(matches)[-1]
            else:
                source_file = remote

            if not os.path.exists(source_file):
                raise FileNotFoundError(f"Source file not found: {source_file}")

            shutil.copy2(source_file, dest)
            sha = sha256_file(dest)
            size = os.path.getsize(dest)

            return DownloadResult(
                file_key=self.config.file_key,
                dest_filename=self.config.dest_filename,
                status="downloaded",
                source_type="network_folder",
                dest_path=dest,
                size_bytes=size,
                sha256=sha,
                duration_seconds=round(time.time() - t0, 3),
                note=f"Copied from: {source_file}",
            )

        except Exception as e:
            return DownloadResult(
                file_key=self.config.file_key,
                dest_filename=self.config.dest_filename,
                status="failed",
                source_type="network_folder",
                dest_path=dest,
                size_bytes=None,
                sha256=None,
                duration_seconds=round(time.time() - t0, 3),
                error=str(e),
            )


class EmailDownloader(BaseDownloader):
    """
    Downloads a file from an email attachment using IMAP.

    STUB - requires implementation
    Searches the inbox for an email matching a subject pattern,
    finds the attachment matching filename_pattern, and saves it.

    To implement:
      1. imaplib is in Python stdlib - no extra install needed
      2. Fill in the TODO section below

    Config required in settings.xlsx Download Sources:
      host:             IMAP server (e.g. imap.gmail.com or outlook.office365.com)
      port:             993 (IMAP SSL)
      username:         email address
      password_env:     env var holding email password or app password
      remote_path:      IMAP folder to search (e.g. INBOX or Finance/QAD Reports)
      filename_pattern: attachment filename pattern to match
                        e.g. revenue_*.xlsx or revenue.xlsx

    NOTE: Gmail requires an App Password (not your regular password).
          Outlook/O365 may require OAuth2 instead of basic auth - if so,
          switch to the MSAL library for token acquisition.
    """

    def download(self) -> DownloadResult:
        t0 = time.time()
        self._ensure_dest_dir()
        dest = self._dest_path()

        try:
            # TODO: Implement email attachment download
            # Reference implementation below - uncomment and adapt:
            #
            # import email
            # import fnmatch
            # import imaplib
            #
            # password = self._get_password()
            # mail = imaplib.IMAP4_SSL(self.config.host, self.config.port or 993)
            # mail.login(self.config.username, password)
            # mail.select(self.config.remote_path or "INBOX")
            #
            # # Search for emails with attachments (adjust search criteria as needed)
            # status, messages = mail.search(None, "ALL")
            # email_ids = messages[0].split()
            # email_ids.reverse()  # most recent first
            #
            # found = False
            # for eid in email_ids[:50]:  # check last 50 emails
            #     status, msg_data = mail.fetch(eid, "(RFC822)")
            #     msg = email.message_from_bytes(msg_data[0][1])
            #     for part in msg.walk():
            #         if part.get_content_disposition() != "attachment":
            #             continue
            #         att_filename = part.get_filename()
            #         if not att_filename:
            #             continue
            #         if fnmatch.fnmatch(att_filename, self.config.filename_pattern):
            #             with open(dest, "wb") as f:
            #                 f.write(part.get_payload(decode=True))
            #             found = True
            #             break
            #     if found:
            #         break
            #
            # mail.logout()
            # if not found:
            #     raise FileNotFoundError(
            #         f"No email attachment matching '{self.config.filename_pattern}' "
            #         f"found in {self.config.remote_path or 'INBOX'}"
            #     )

            raise NotImplementedError(
                f"EmailDownloader is a stub. To enable email download for "
                f"'{self.config.file_key}':\n"
                f"  1. Open src/download.py and find EmailDownloader.download()\n"
                f"  2. Uncomment and adapt the TODO block\n"
                f"  3. For Gmail: use an App Password (not your regular password)\n"
                f"  4. For Outlook/O365 with MFA: replace imaplib with MSAL OAuth2\n"
                f"  5. Set enabled=true, host, port, username, password_env,\n"
                f"     remote_path (folder), filename_pattern in settings.xlsx"
            )

        except NotImplementedError:
            raise
        except Exception as e:
            return DownloadResult(
                file_key=self.config.file_key,
                dest_filename=self.config.dest_filename,
                status="failed",
                source_type="email",
                dest_path=dest,
                size_bytes=None,
                sha256=None,
                duration_seconds=round(time.time() - t0, 3),
                error=str(e),
            )


DOWNLOADER_REGISTRY = {
    "manual": ManualDownloader,
    "qad_playwright": QADPlaywrightDownloader,
    "sftp": SFTPDownloader,
    "http": HTTPDownloader,
    "sharepoint": SharePointDownloader,
    "network_folder": NetworkFolderDownloader,
    "email": EmailDownloader,
}


def get_downloader(config: DownloadConfig) -> BaseDownloader:
    cls = DOWNLOADER_REGISTRY.get(config.source_type)
    if cls is None:
        valid = ", ".join(DOWNLOADER_REGISTRY.keys())
        raise ValueError(
            f"Unknown source_type '{config.source_type}' for {config.file_key}. "
            f"Valid options: {valid}. "
            f"Check the Download Sources sheet in config/settings.xlsx."
        )
    return cls(config)


def run_download(month: str, config: dict, files: list[str] | None = None) -> DownloadSummary:
    """
    Download QAD raw files into data/raw_temp/YYYY/MM/.

    Args:
        month: YYYY-MM
        config: loaded from config_loader.load_settings()
        files: optional list of file keys to download
               e.g. ["revenue", "order_backlog"]
               If None, download all three files.

    Returns DownloadSummary with results for each file.
    """
    dest_dir = config["paths"]["raw_temp_month_dir"]
    ensure_dir(dest_dir)

    log_path = os.path.join(dest_dir, "download_log.json")
    logger = setup_logger(config["paths"]["log_path"])

    file_map = {
        "revenue": config["paths"]["revenue_filename"],
        "order_backlog": config["paths"]["backlog_filename"],
        "gl_transactions": config["paths"]["gl_filename"],
    }

    target_files = files if files else list(file_map.keys())

    results: list[DownloadResult] = []
    for file_key in target_files:
        if file_key not in file_map:
            logger.warning("Unknown file key '%s'. Skipping.", file_key)
            continue

        src_cfg = config.get("download_sources", {}).get(file_key, {})

        dl_config = DownloadConfig(
            file_key=file_key,
            dest_filename=file_map[file_key],
            dest_dir=dest_dir,
            source_type=str(src_cfg.get("source_type", "manual") or "manual"),
            enabled=bool(src_cfg.get("enabled", False)),
            host=str(src_cfg.get("host", "") or ""),
            port=src_cfg.get("port"),
            username=str(src_cfg.get("username", "") or ""),
            password_env=str(src_cfg.get("password_env", "") or ""),
            remote_path=str(src_cfg.get("remote_path", "") or ""),
            filename_pattern=str(src_cfg.get("filename_pattern", "") or ""),
            timeout_seconds=int(src_cfg.get("timeout_seconds", 120) or 120),
        )

        # Skip disabled non-manual sources.
        if not dl_config.enabled and dl_config.source_type != "manual":
            logger.info(
                "[%s] source_type=%s but enabled=false. Skipping.",
                file_key,
                dl_config.source_type,
            )
            results.append(
                DownloadResult(
                    file_key=file_key,
                    dest_filename=file_map[file_key],
                    status="skipped_disabled",
                    source_type=dl_config.source_type,
                    dest_path=os.path.join(dest_dir, file_map[file_key]),
                    size_bytes=None,
                    sha256=None,
                    duration_seconds=0,
                    note="Set enabled=true in Download Sources sheet to activate.",
                )
            )
            continue

        logger.info("[%s] Downloading via %s...", file_key, dl_config.source_type)
        downloader = get_downloader(dl_config)

        try:
            result = downloader.download()
        except NotImplementedError as e:
            # Stub not yet implemented - treat as manual, do not crash.
            result = DownloadResult(
                file_key=file_key,
                dest_filename=file_map[file_key],
                status="skipped_manual",
                source_type=dl_config.source_type,
                dest_path=os.path.join(dest_dir, file_map[file_key]),
                size_bytes=None,
                sha256=None,
                duration_seconds=0,
                note=str(e),
            )

        results.append(result)
        _log_result(logger, result)

    statuses = {r.status for r in results}
    if "failed" in statuses:
        successful_or_skipped = any(
            r.status in {"downloaded", "skipped_manual", "skipped_disabled"}
            for r in results
        )
        overall = "partial" if successful_or_skipped else "failed"
    elif all(r.status in ("skipped_manual", "skipped_disabled") for r in results):
        overall = "all_manual"
    elif "downloaded" in statuses:
        overall = "complete"
    else:
        overall = "all_manual"

    summary = DownloadSummary(
        month=month,
        download_timestamp=datetime.now().isoformat(),
        results=results,
        overall_status=overall,
        download_log_path=log_path,
    )

    log_data = {
        "month": month,
        "download_timestamp": summary.download_timestamp,
        "overall_status": overall,
        "dest_dir": dest_dir,
        "files": {
            r.file_key: {
                "status": r.status,
                "source_type": r.source_type,
                "dest_path": r.dest_path,
                "size_bytes": r.size_bytes,
                "sha256": r.sha256,
                "duration_seconds": r.duration_seconds,
                "error": r.error,
                "note": r.note,
            }
            for r in results
        },
    }
    with open(log_path, "w", encoding="utf-8") as f:
        json.dump(log_data, f, indent=2)

    _print_download_summary(results, dest_dir)
    return summary


def _log_result(logger, result: DownloadResult):
    if result.status == "downloaded":
        logger.info(
            "  [%s] OK  %s  %s bytes  %ss",
            result.file_key,
            result.dest_filename,
            result.size_bytes,
            result.duration_seconds,
        )
    elif result.status in ("skipped_manual", "skipped_disabled"):
        logger.info(
            "  [%s] SKIP (%s)  %s",
            result.file_key,
            result.status,
            result.note or "",
        )
    elif result.status == "failed":
        logger.error("  [%s] FAIL  %s", result.file_key, result.error)


def _print_download_summary(results: list[DownloadResult], dest_dir: str):
    print(f"\n  Download summary -> {dest_dir}")
    print(f"  {'File':<28} {'Source':<16} {'Status':<20} {'Size':>10}")
    print(f"  {'-' * 28} {'-' * 16} {'-' * 20} {'-' * 10}")
    for result in results:
        size_str = f"{result.size_bytes:,}" if result.size_bytes else "-"
        print(
            f"  {result.dest_filename:<28} "
            f"{result.source_type:<16} "
            f"{result.status:<20} "
            f"{size_str:>10}"
        )
        if result.note and result.status != "downloaded":
            first_line = result.note.split("\n")[0][:72]
            print(f"  {'':28} {first_line}")
        if result.error:
            print(f"  {'':28} ERROR: {result.error[:72]}")


if __name__ == "__main__":
    import argparse

    from src.config_loader import load_settings

    parser = argparse.ArgumentParser(description="Download QAD raw files to raw_temp")
    parser.add_argument("--month", required=True, help="YYYY-MM")
    parser.add_argument(
        "--file",
        nargs="+",
        choices=["revenue", "order_backlog", "gl_transactions"],
        help="Download specific files only. Default: all three.",
    )
    args = parser.parse_args()

    config = load_settings()
    config["month"] = args.month

    summary = run_download(args.month, config, files=args.file)

    print(f"\n  Overall status: {summary.overall_status}")
    if summary.overall_status == "all_manual":
        print("  All files set to manual. Place QAD files in:")
        print(f"  {config['paths']['raw_temp_month_dir']}")
        print("  Then use menu option 2 (Promote) or run:")
        print(f"  python src/run.py promote --month {args.month}")
