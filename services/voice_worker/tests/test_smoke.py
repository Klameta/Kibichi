import unittest

import voice_worker


class VoiceWorkerSmokeTest(unittest.TestCase):
    def test_package_is_importable(self):
        self.assertEqual(voice_worker.__version__, "0.1.0")


if __name__ == "__main__":
    unittest.main()
