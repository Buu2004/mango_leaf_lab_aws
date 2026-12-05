
import argparse
import json
from pathlib import Path

from backend.worker.inference import predict_image_bytes
from ml.model import load_model


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Test the inference worker locally"
    )

    parser.add_argument(
        "image",
        type=Path,
        help="Path to a mango leaf image",
    )

    args = parser.parse_args()

    if not args.image.is_file():
        parser.error(f"Image not found: {args.image}")

    model = load_model()

    image_bytes = args.image.read_bytes()

    result = predict_image_bytes(
        model,
        image_bytes,
    )

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
