
from pathlib import Path

import tensorflow as tf


IMAGE_SIZE = (224, 224)

CLASS_NAMES = (
    "Anthracnose",
    "Bacterial Canker",
    "Cutting Weevil",
    "Die Back",
    "Gall Midge",
    "Healthy",
    "Powdery Mildew",
    "Sooty Mould",
)

WEIGHTS_PATH = (
    Path(__file__).resolve().parents[1]
    / "weight"
    / "efficientnetb0-Mango Diseases-weights.h5"
)


def build_model() -> tf.keras.Model:
    layers = tf.keras.layers

    base = tf.keras.applications.EfficientNetB0(
        include_top=False,
        weights=None,
        input_shape=(224, 224, 3),
        pooling="max",
    )

    model = tf.keras.Sequential(
        [
            base,
            layers.BatchNormalization(
                axis=-1,
                momentum=0.99,
                epsilon=0.001,
            ),
            layers.Dense(256, activation="relu"),
            layers.Dropout(0.45),
            layers.Dense(8, activation="softmax"),
        ]
    )

    return model


def load_model(
    weights_path: str | Path = WEIGHTS_PATH,
) -> tf.keras.Model:
    weights_path = Path(weights_path)

    if not weights_path.is_file():
        raise FileNotFoundError(
            f"Weights file not found: {weights_path}"
        )

    model = build_model()
    model.build((None, 224, 224, 3))
    model.load_weights(str(weights_path))

    return model
