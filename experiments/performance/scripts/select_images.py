"""Draw a fixed, class-balanced evaluation set from the local dataset.

Usage:
    python select_images.py
    python select_images.py --source ../pictures_archive --per-class 2 --seed 42

Picks --per-class images from every class folder with a fixed random seed,
copies them byte-for-byte to dataset/evaluation_images/ as image_001.jpg,
image_002.jpg, ... and writes results/evaluation_selection.csv recording
where each image came from. Both image folders are git-ignored; the CSV is
committed so the same set can be rebuilt from the original dataset.

Next step:
    python make_manifest.py ../dataset/evaluation_images --labels ../results/evaluation_selection.csv
"""

import argparse
import random
import shutil
from pathlib import Path

from common import PERF_DIR, RESULTS_DIR, write_csv

EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
FIELDS = ["image_id", "label", "source_file"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, default=PERF_DIR / "pictures_archive")
    parser.add_argument("--out", type=Path, default=PERF_DIR / "dataset" / "evaluation_images")
    parser.add_argument("--per-class", type=int, default=2)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--force", action="store_true",
        help="Allow writing into a non-empty output folder",
    )
    args = parser.parse_args()

    classes = sorted(path for path in args.source.iterdir() if path.is_dir())
    if not classes:
        parser.error(f"No class folders in {args.source}")
    if args.out.exists() and any(args.out.iterdir()) and not args.force:
        parser.error(f"{args.out} is not empty; use --force to overwrite")
    args.out.mkdir(parents=True, exist_ok=True)

    rng = random.Random(args.seed)
    rows = []
    for folder in classes:
        files = sorted(
            path for path in folder.iterdir()
            if path.is_file() and path.suffix.lower() in EXTENSIONS
        )
        if len(files) < args.per_class:
            parser.error(f"{folder.name}: only {len(files)} images")
        for path in rng.sample(files, args.per_class):
            image_id = f"image_{len(rows) + 1:03d}"
            extension = ".jpg" if path.suffix.lower() == ".jpeg" else path.suffix.lower()
            shutil.copyfile(path, args.out / f"{image_id}{extension}")
            rows.append({
                "image_id": image_id,
                "label": folder.name,
                "source_file": f"{folder.name}/{path.name}",
            })

    out_csv = RESULTS_DIR / "evaluation_selection.csv"
    write_csv(out_csv, rows, FIELDS)
    print(f"Copied {len(rows)} images ({args.per_class} per class, seed {args.seed}) to {args.out}")
    print(f"Wrote {out_csv}")


if __name__ == "__main__":
    main()
