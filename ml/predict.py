
import argparse
from pathlib import Path

import numpy as np
import tensorflow as tf

from .model import CLASS_NAMES, IMAGE_SIZE, load_model


def predict_image(
    model: tf.keras.Model,
    image_path: str | Path,
) -> tuple[str, float]:
    image_path = Path(image_path)

    if not image_path.is_file():
        raise FileNotFoundError(
            f"Image not found: {image_path}"
        )

    image = tf.keras.utils.load_img(
        str(image_path),
        target_size=IMAGE_SIZE,
        color_mode="rgb",
    )

    image_array = tf.keras.utils.img_to_array(image)

    batch = np.expand_dims(
        image_array,
        axis=0,
    )

    probabilities = model.predict(
        batch,
        verbose=0,
    )[0]

    predicted_index = int(np.argmax(probabilities))

    return (
        CLASS_NAMES[predicted_index],
        float(probabilities[predicted_index]),
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Mango leaf disease prediction"
    )

    parser.add_argument(
        "image",
        nargs="?",
        type=Path,
        help="Path to the mango leaf image",
    )

    args = parser.parse_args()

    model = load_model()

    print("Model loaded successfully")
    print(f"TensorFlow: {tf.__version__}")
    print(f"Output shape: {model.output_shape}")

    if args.image is None:
        return

    disease, confidence = predict_image(
        model,
        args.image,
    )

    print(f"Disease: {disease}")
    print(f"Confidence: {confidence:.4f}")


if __name__ == "__main__":
    main()
