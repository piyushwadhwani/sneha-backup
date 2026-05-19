"""One-shot helper: zip every .xlsx / .csv under data/ and mappings/
with AES-256 password ('123456'). Extract with 7-Zip / WinRAR / PeaZip —
Windows Explorer's built-in 'Extract All' does not support AES zips.
"""
from pathlib import Path
import pyzipper

OUT = Path("data_mappings_xlsx_csv.zip")
PASSWORD = b"123456"
ROOTS = ("data", "mappings")
EXTS = {".xlsx", ".csv"}


def main() -> None:
    files = sorted(
        p
        for root in ROOTS
        for p in Path(root).rglob("*")
        if p.is_file() and p.suffix.lower() in EXTS
    )

    with pyzipper.AESZipFile(
        OUT,
        "w",
        compression=pyzipper.ZIP_DEFLATED,
        encryption=pyzipper.WZ_AES,
    ) as zf:
        zf.setpassword(PASSWORD)
        for p in files:
            zf.write(p, arcname=p.as_posix())

    size_mib = OUT.stat().st_size / 1024 / 1024
    print(f"Wrote {OUT}  ({len(files)} files, {size_mib:.1f} MiB)")


if __name__ == "__main__":
    main()
