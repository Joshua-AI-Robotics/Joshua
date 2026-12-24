"""Exercise the packaged adapter without a model environment or a ROS node."""

import unittest
from unittest.mock import patch

from ai.inference.manifest import load_manifest
from ai.models.registry import create_adapter
from ai.proto import ai_model_pb2
from config.proto.config_pb2 import Config


class ModelLoadingTest(unittest.TestCase):
    def test_loads_adapter_in_current_process(self):
        config = Config()
        model = config.ai.models.single_models.add(model_type=ai_model_pb2.RANDOM_NOISE)
        noise = model.random_noise_config
        noise.output_size = 1
        noise.output_ranges.add(low=0, high=1)
        with patch("os.execve", side_effect=AssertionError), patch(
            "subprocess.Popen", side_effect=AssertionError
        ):
            manifest = load_manifest(model.model_type)
            adapter = create_adapter(model, config)
            self.assertEqual(type(adapter).__name__, manifest.entrypoint.split(":")[1])
            adapter.validate()


if __name__ == "__main__":
    unittest.main()
