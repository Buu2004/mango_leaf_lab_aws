"""Build a checksum manifest for the fixed evaluation image set.

Usage:
    python make_manifest.py path/to/evaluation_images
    python make_manifest.py path/to/evaluation_images --labels labels.csv
    python make_manifest.py path/to/dataset_root --label-from-folder

The images themselves stay outside Git; only this manifest is committed.
The `filename` column must match the file name you upload through the
website, because the worker's DynamoDB record keeps the original file name
and build_tables.py uses it to map prediction IDs back to image IDs.
"""

import argparse
import csv
import hashlib
from pathlib import Path

from PIL import Image

from common import MANIFEST_CSV, write_csv

EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
FRONTEND_LIMIT_BYTES = 5 * 1024 * 1024

FIELDS = [
    "image_id",
    "filename",
    "label",
    "bytes",
    "width",
    "height",
    "mode",
    "format",
    "md5",
    "sha256",
]


def digest(path: Path, algorithm: str) -> str:
    hasher = hashlib.new(algorithm)
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def read_labels(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return {
            row["image_id"].strip(): row["label"].strip()
            for row in csv.DictReader(handle)
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("image_dir", type=Path)
    parser.add_argument(
        "--labels",
        type=Path,
        help="CSV with columns image_id,label (optional)",
    )
    parser.add_argument(
        "--label-from-folder",
        action="store_true",
        help="Use each image's parent folder name as its label",
    )
    parser.add_argument("--out", type=Path, default=MANIFEST_CSV)
    args = parser.parse_args()

    if not args.image_dir.is_dir():
        parser.error(f"Not a directory: {args.image_dir}")

    files = sorted(
        path for path in args.image_dir.rglob("*")
        if path.is_file() and path.suffix.lower() in EXTENSIONS
    )
    if not files:
        parser.error("No .jpg/.jpeg/.png/.webp images found")

    labels = read_labels(args.labels)
    names = [path.name for path in files]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise SystemExit(
            "File names must be unique (they identify uploads): "
            + ", ".join(duplicates)
        )

    rows = []
    for path in files:
        with Image.open(path) as image:
            width, height = image.size
            mode, fmt = image.mode, image.format
        size = path.stat().st_size
        image_id = path.stem
        label = labels.get(image_id, "")
        if args.label_from_folder:
            label = path.parent.name
        rows.append({
            "image_id": image_id,
            "filename": path.name,
            "label": label,
            "bytes": size,
            "width": width,
            "height": height,
            "mode": mode,
            "format": fmt,
            "md5": digest(path, "md5"),
            "sha256": digest(path, "sha256"),
        })
        if size > FRONTEND_LIMIT_BYTES:
            print(f"WARNING {path.name}: {size} bytes exceeds the 5 MiB website limit")

    write_csv(args.out, rows, FIELDS)

    fingerprint = hashlib.sha256(
        "".join(row["sha256"] for row in rows).encode()
    ).hexdigest()[:12]
    print(f"Wrote {len(rows)} images to {args.out}")
    print(f"Dataset fingerprint (use as dataset_version): sha256:{fingerprint}")


if __name__ == "__main__":
    main()
