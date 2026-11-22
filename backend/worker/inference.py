
from io import BytesIO

import numpy as np
import tensorflow as tf

from ml.model import CLASS_NAMES, IMAGE_SIZE


def predict_image_bytes(
    model: tf.keras.Model,
    image_bytes: bytes,
) -> dict:
    if not image_bytes:
        raise ValueError("Image is empty")

    image = tf.keras.utils.load_img(
        BytesIO(image_bytes),
        color_mode="rgb",
        target_size=IMAGE_SIZE,
    )

    batch = np.expand_dims(
        tf.keras.utils.img_to_array(image),
        axis=0,
    )

    probabilities = model.predict(
        batch,
        verbose=0,
    )[0]

    top_indices = np.argsort(probabilities)[::-1][:3]

    top3 = [
        {
            "label": CLASS_NAMES[int(index)],
            "confidence": float(probabilities[index]),
        }
        for index in top_indices
    ]

    return {
        "label": top3[0]["label"],
        "confidence": top3[0]["confidence"],
        "top3": top3,
    }
