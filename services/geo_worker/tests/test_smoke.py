import unittest

import geo_worker


class GeoWorkerSmokeTest(unittest.TestCase):
    def test_package_is_importable(self):
        self.assertEqual(geo_worker.__version__, "0.1.0")


if __name__ == "__main__":
    unittest.main()
