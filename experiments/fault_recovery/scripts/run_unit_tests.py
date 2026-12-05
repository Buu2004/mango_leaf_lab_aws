"""Run worker control-flow tests without TensorFlow or live AWS calls.

The ML modules are replaced only inside this test process. This does not
validate model loading, TensorFlow compatibility, AWS IAM, or SQS redrive.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

inference = types.ModuleType("backend.worker.inference")
inference.predict_image_bytes = Mock(name="predict_image_bytes")
model = types.ModuleType("ml.model")
model.load_model = Mock(name="load_model")
sys.modules["backend.worker.inference"] = inference
sys.modules["ml.model"] = model

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
