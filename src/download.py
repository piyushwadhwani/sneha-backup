from __future__ import annotations

import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

# Support direct execution: python src/download.py
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.utils import ensure_dir, setup_logger, sha256_file
from src.download_contracts import (
    BaseDownloader,
    DownloadConfig,
    DownloadResult,
    DownloadSummary,
)
from src.downloaders.qad import QADDownloader, QADReportDownloader

LOGGER = logging.getLogger(__name__)

ProgressCallback = Callable[[str, str, int, int], None]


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
    "qad_playwright": QADDownloader,
    "qad_report": QADReportDownloader,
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


def patch_download_month_paths(config: dict, month: str) -> None:
    """Update month-scoped path values used by the download stage."""
    config["month"] = month
    year, month_num = month.split("-")

    paths = config.get("paths", {})
    raw_temp_root = Path(paths.get("raw_temp_root", "data/raw_temp"))
    raw_root = Path(paths.get("raw_root", "data/raw"))
    finalized_root = Path(paths.get("finalized_root", "data/finalized"))

    paths.update(
        {
            "raw_temp_month_dir": str(raw_temp_root / year / month_num),
            "raw_month_dir": str(raw_root / year / month_num),
            "finalized_month_dir": str(finalized_root / year / month_num),
            "snapshot_dir": str(Path("mappings") / "snapshots" / year / month_num),
            "log_path": str(Path("logs") / year / month_num / f"v{config.get('run_version', 1)}_run.log"),
            "raw_revenue_path": str(raw_root / year / month_num / paths["revenue_filename"]),
            "raw_backlog_path": str(raw_root / year / month_num / paths["backlog_filename"]),
            "raw_gl_path": str(raw_root / year / month_num / paths["gl_filename"]),
        }
    )
    config["paths"] = paths


def run_download(
    month: str,
    config: dict,
    files: list[str] | None = None,
    *,
    credentials: dict | None = None,
    progress_callback: ProgressCallback | None = None,
) -> DownloadSummary:
    """
    Download QAD raw files into the period's raw folder
    (``data/raw/{YYYY}/{MM}/`` in the warehouse architecture).

    Args:
        month: YYYY-MM
        config: loaded from src.config.load_config() (as a dict via to_dict())
        files: optional list of file keys to download.
            If None, download enabled download source keys only.
        credentials: dict with 'password' and 'totp' for QAD; forwarded to
            QADDownloader.download_many.  Required only when QAD sources
            are in the batch.
        progress_callback: callable
            ``(source_key, status, current_idx, total)``.  Fired once at the
            start of the batch (``source_key='__batch__'``, ``status='starting'``)
            and once per completed source.  Callback failures are swallowed
            so they cannot abort the batch.

    Returns DownloadSummary with results for each file.
    """
    if config.get("month") != month:
        patch_download_month_paths(config, month)

    # Database-transformation: write directly into the canonical
    # data/raw/{YYYY}/{MM}/ folder; the raw_temp staging layer is retired.
    paths = config.get("paths", {}) or {}
    dest_dir = paths.get("raw_month_dir")
    if not dest_dir:
        raw_root = Path(paths.get("raw_root", "data/raw"))
        year, month_num = month.split("-")
        dest_dir = str(raw_root / year / month_num)
        paths["raw_month_dir"] = dest_dir
        config["paths"] = paths
    ensure_dir(dest_dir)

    log_path = os.path.join(dest_dir, "download_log.json")
    # log_path for setup_logger: derive a default when the new-arch config
    # dict doesn't expose one (it usually does via _derive_paths).
    logger_path = config["paths"].get("log_path")
    if not logger_path:
        year, month_num = month.split("-")
        logger_path = str(Path("logs") / year / month_num / "run.log")
        config["paths"]["log_path"] = logger_path
    logger = setup_logger(logger_path)

    file_map = {
        "revenue": config["paths"].get("revenue_filename", "revenue.xlsx"),
        "order_backlog": config["paths"].get("backlog_filename", "order_backlog.xlsx"),
        "gl_transactions": config["paths"].get("gl_filename", "gl_transactions.xlsx"),
    }

    # Include any extra file keys defined in Download Sources (e.g. qad_report rows)
    download_sources = config.get("download_sources", {})
    extra_keys = [k for k in download_sources if k not in file_map]
    all_known_keys = list(file_map.keys()) + extra_keys

    if files:
        target_files = files
    else:
        # Default behavior: only process enabled download source entries.
        target_files = [
            file_key
            for file_key in all_known_keys
            if bool((download_sources.get(file_key) or {}).get("enabled", False))
        ]

    ordered_keys: list[str] = []
    results_by_key: dict[str, DownloadResult] = {}
    non_qad_configs: list[DownloadConfig] = []
    qad_configs: list[DownloadConfig] = []
    qad_report_configs: list[DownloadConfig] = []

    for file_key in target_files:
        if file_key not in file_map and file_key not in download_sources:
            logger.warning("Unknown file key '%s'. Skipping.", file_key)
            continue

        src_cfg = download_sources.get(file_key, {})

        # Database-transformation: manual sources (revenue, order_backlog,
        # gl_transactions in the current settings.xlsx) are uploaded via the
        # Streamlit UI, never downloaded.  Filter them out here rather than
        # editing config/settings.xlsx so the workbook stays as-is.
        if str(src_cfg.get("source_type", "manual") or "manual").lower() == "manual":
            logger.debug(
                "Skipping manual source '%s' (no automated download).",
                file_key,
            )
            continue

        ordered_keys.append(file_key)

        # dest_filename: use file_map for the 3 known keys; otherwise read from source config
        if file_key in file_map:
            resolved_dest_filename = file_map[file_key]
        else:
            resolved_dest_filename = str(src_cfg.get("dest_filename") or f"{file_key}.xlsx")

        resolved_dest_dir = str(src_cfg.get("dest_dir") or dest_dir)

        resolved_options = dict(src_cfg.get("options", {}) or {})
        if "log_path" not in resolved_options:
            resolved_options["log_path"] = config["paths"]["log_path"]

        dl_config = DownloadConfig(
            file_key=file_key,
            dest_filename=resolved_dest_filename,
            dest_dir=resolved_dest_dir,
            source_type=str(src_cfg.get("source_type", "manual") or "manual"),
            enabled=bool(src_cfg.get("enabled", False)),
            host=str(src_cfg.get("host", "") or ""),
            port=src_cfg.get("port"),
            username=str(src_cfg.get("username", "") or ""),
            password_env=str(src_cfg.get("password_env", "") or ""),
            remote_path=str(src_cfg.get("remote_path", "") or ""),
            filename_pattern=str(src_cfg.get("filename_pattern", "") or ""),
            timeout_seconds=int(src_cfg.get("timeout_seconds", 120) or 120),
            options=resolved_options,
        )

        # Skip disabled non-manual sources.
        if not dl_config.enabled and dl_config.source_type != "manual":
            logger.info(
                "[%s] source_type=%s but enabled=false. Skipping.",
                file_key,
                dl_config.source_type,
            )
            skipped = DownloadResult(
                file_key=file_key,
                dest_filename=resolved_dest_filename,
                status="skipped_disabled",
                source_type=dl_config.source_type,
                dest_path=os.path.join(resolved_dest_dir, resolved_dest_filename),
                size_bytes=None,
                sha256=None,
                duration_seconds=0,
                note="Set enabled=true in Download Sources sheet to activate.",
            )
            results_by_key[file_key] = skipped
            _log_result(logger, skipped)
            continue

        if dl_config.source_type == "qad_playwright":
            qad_configs.append(dl_config)
        elif dl_config.source_type == "qad_report":
            qad_report_configs.append(dl_config)
        else:
            non_qad_configs.append(dl_config)

    # Progress callback: announce batch start.  Callback failures are
    # swallowed so a buggy UI hook cannot abort the download.
    total_to_run = len(qad_configs) + len(qad_report_configs) + len(non_qad_configs)
    started_at = datetime.now()
    if progress_callback is not None:
        try:
            progress_callback("__batch__", "starting", 0, total_to_run)
        except Exception:
            LOGGER.exception("progress_callback failed at batch start")

    _completed_count = [0]  # mutable counter shared with the helper below

    def _fire_progress(result: DownloadResult) -> None:
        if progress_callback is None:
            return
        _completed_count[0] += 1
        try:
            progress_callback(
                result.file_key, result.status, _completed_count[0], total_to_run,
            )
        except Exception:
            LOGGER.exception("progress_callback failed for %s", result.file_key)

    for dl_config in non_qad_configs:
        logger.info("[%s] Downloading via %s...", dl_config.file_key, dl_config.source_type)
        downloader = get_downloader(dl_config)

        try:
            result = downloader.download()
        except NotImplementedError as e:
            # Stub not yet implemented - treat as manual, do not crash.
            result = DownloadResult(
                file_key=dl_config.file_key,
                dest_filename=dl_config.dest_filename,
                status="skipped_manual",
                source_type=dl_config.source_type,
                dest_path=os.path.join(dest_dir, dl_config.dest_filename),
                size_bytes=None,
                sha256=None,
                duration_seconds=0,
                note=str(e),
            )

        results_by_key[dl_config.file_key] = result
        _log_result(logger, result)
        _fire_progress(result)

    if qad_configs:
        logger.info("[QAD] Processing %s files in one shared browser session.", len(qad_configs))
        qad_results = QADDownloader.download_many(
            qad_configs, month=month, credentials=credentials,
        )
        for result in qad_results:
            results_by_key[result.file_key] = result
            _log_result(logger, result)
            _fire_progress(result)

    if qad_report_configs:
        logger.info(
            "[QAD Report] Processing %s report downloads in one shared browser session.",
            len(qad_report_configs),
        )
        qad_report_results = QADReportDownloader.download_many(
            qad_report_configs, month=month, credentials=credentials,
        )
        for result in qad_report_results:
            results_by_key[result.file_key] = result
            _log_result(logger, result)
            _fire_progress(result)

    results: list[DownloadResult] = [
        results_by_key[key] for key in ordered_keys if key in results_by_key
    ]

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
    _write_audit_run(month, results, started_at=started_at)
    return summary


def _write_audit_run(
    period: str,
    results: list[DownloadResult],
    *,
    started_at: datetime,
) -> None:
    """Persist a single audit_run row of run_type='download'.

    Failures are logged but never raised — audit is observational, never
    on the critical path for the download itself.
    """
    try:
        from src import warehouse
    except Exception as exc:  # pragma: no cover
        LOGGER.warning("audit_run write skipped (warehouse import failed: %s)", exc)
        return

    run_id = str(uuid.uuid4())
    ended_at = datetime.now()
    inserted = sum(1 for r in results if r.status == "downloaded")
    failed = sum(1 for r in results if r.status == "failed")
    sha_map = {r.file_key: r.sha256 for r in results if r.sha256}
    notes = (
        f"period={period}; total={len(results)}; downloaded={inserted}; "
        f"failed={failed}"
    )

    try:
        with warehouse.connect() as conn:
            warehouse.init_schema(conn)
            conn.execute(
                "INSERT INTO audit_run (run_id, report_period, run_type, "
                "started_at, ended_at, rows_deleted, rows_inserted, "
                "sha256_inputs_json, notes) "
                "VALUES (?, ?, 'download', ?, ?, 0, ?, ?, ?)",
                [
                    run_id,
                    period,
                    started_at,
                    ended_at,
                    inserted,
                    json.dumps(sha_map, sort_keys=True),
                    notes,
                ],
            )
    except Exception as exc:
        LOGGER.warning("audit_run write failed for %s: %s", period, exc)


# ---------------------------------------------------------------------------
# Public API for the Streamlit UI and the CLI
# ---------------------------------------------------------------------------

def download_period(
    period: str,
    config,
    credentials: dict | None = None,
    *,
    sources: list[str] | None = None,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, DownloadResult]:
    """Streamlit-/CLI-friendly wrapper around :func:`run_download`.

    Accepts either a :class:`~src.config.PipelineConfig` instance or a plain
    config dict.  Returns a mapping of source_key -> DownloadResult.

    Args:
        period:   Reporting month in 'YYYY-MM' format.
        config:   PipelineConfig or dict.  Manual sources are skipped here;
                  no edit to settings.xlsx is required.
        credentials: Dict with 'password' and 'totp'.  Required when any QAD
                  source is in the batch.
        sources:  Optional list of source keys to restrict the batch.
        progress_callback: see :func:`run_download`.
    """
    if hasattr(config, "to_dict"):
        cfg_dict = config.to_dict()
    elif isinstance(config, dict):
        cfg_dict = config
    else:
        raise TypeError(
            f"config must be PipelineConfig or dict; got {type(config).__name__}"
        )

    summary = run_download(
        period,
        cfg_dict,
        files=sources,
        credentials=credentials,
        progress_callback=progress_callback,
    )
    return {r.file_key: r for r in summary.results}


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
    import getpass

    parser = argparse.ArgumentParser(
        prog="python -m src.download",
        description=(
            "Download QAD raw files for a reporting period into "
            "data/raw/{YYYY}/{MM}/."
        ),
    )
    parser.add_argument("--month", required=True, help="YYYY-MM")
    parser.add_argument(
        "--file",
        nargs="+",
        help=(
            "Download specific file key(s) only, e.g. any custom key from "
            "Download Sources. Manual-source keys (revenue, order_backlog, "
            "gl_transactions) are uploaded via the UI and cannot be downloaded."
        ),
    )
    parser.add_argument(
        "--qad-report",
        "--qad_report",
        dest="qad_report",
        help=(
            "Download exactly one qad_report by file key from Download Sources. "
            "Cannot be combined with --file."
        ),
    )
    parser.add_argument(
        "--settings",
        default="config/settings.xlsx",
        help="Path to settings.xlsx (default: config/settings.xlsx).",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    # Database-transformation: settings live in src.config now.
    from src.config import load_config

    pipeline_cfg = load_config(settings_path=args.settings, report_month=args.month)
    config = pipeline_cfg.to_dict()
    selected_files = args.file

    if args.qad_report:
        if args.file:
            parser.error("Use either --file or --qad-report, not both.")

        download_sources = config.get("download_sources", {})
        src_cfg = download_sources.get(args.qad_report)

        if src_cfg is None:
            available_reports = sorted(
                key for key, cfg in download_sources.items() if str(cfg.get("source_type", "")) == "qad_report"
            )
            available_msg = ", ".join(available_reports) if available_reports else "none"
            parser.error(
                f"Unknown qad_report key '{args.qad_report}'. Available qad_report keys: {available_msg}."
            )

        if str(src_cfg.get("source_type", "")) != "qad_report":
            parser.error(
                f"File key '{args.qad_report}' is source_type='{src_cfg.get('source_type')}', not 'qad_report'."
            )

        selected_files = [args.qad_report]

    patch_download_month_paths(config, args.month)

    # Credentials: env-var fast path for integration tests / unattended runs.
    # If both QAD_PASSWORD and QAD_AUTHENTICATOR_TOKEN are set we skip the
    # interactive prompts; otherwise fall back to getpass + input() (the
    # downloader will still pop the Tkinter dialog if only one is set,
    # because credentials=None triggers that path).
    env_pwd = os.environ.get("QAD_PASSWORD", "").strip()
    env_totp = os.environ.get("QAD_AUTHENTICATOR_TOKEN", "").strip()
    if env_pwd and env_totp:
        cli_creds: dict | None = {"password": env_pwd, "totp": env_totp}
    else:
        pwd = env_pwd or getpass.getpass("QAD password: ")
        totp = env_totp or input("QAD one-time TOTP code: ").strip()
        cli_creds = {"password": pwd, "totp": totp}

    summary = run_download(
        args.month,
        config,
        files=selected_files,
        credentials=cli_creds,
    )

    print(f"\n  Overall status: {summary.overall_status}")
    if summary.overall_status == "all_manual":
        print("  All files set to manual. Place QAD files in:")
        print(f"  {config['paths']['raw_month_dir']}")
