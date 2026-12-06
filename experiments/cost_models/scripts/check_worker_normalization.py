"""Check whether the worker's EfficientNetB0 applies its ImageNet normalisation after loading the .h5 weights.

Run from the repository root, in the worker image or any environment with backend/worker/requirements.txt installed:
    python experiments/cost_models/scripts/check_worker_normalization.py ["path/to/efficientnetb0-Mango Diseases-weights.h5"]

Under Keras 3, Normalization layers only use the loaded mean/variance after finalize_state(); ml/model.py does not call it.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path.cwd()))
from ml import model as mlmodel  # noqa: E402
import keras  # noqa: E402
import tensorflow as tf  # noqa: E402


def normalization_layer(m):
    return next(l for l in m.layers[0].layers if l.__class__.__name__ == "Normalization")


weights = sys.argv[1] if len(sys.argv) > 1 else mlmodel.WEIGHTS_PATH
x = np.random.RandomState(0).uniform(0, 255, (8, 224, 224, 3)).astype("float32")

deployed = mlmodel.load_model(weights)
p_deployed = deployed.predict(x, verbose=0)

fixed = mlmodel.load_model(weights)
normalization_layer(fixed).finalize_state()
p_fixed = fixed.predict(x, verbose=0)

used = np.array(normalization_layer(deployed).mean).ravel()[:3]
print(f"TensorFlow {tf.__version__}, Keras {keras.__version__}")
print(f"Normalization mean used by ml/model.py: {np.round(used, 3)} (expected [0.485 0.456 0.406])")
print(f"Max probability difference vs finalize_state(): {np.abs(p_deployed - p_fixed).max():.4f}")
print("AFFECTED: add finalize_state() after load_weights()" if np.abs(p_deployed - p_fixed).max() > 1e-4 else "OK: normalisation is applied")
