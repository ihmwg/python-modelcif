import utils
import os
import sys
import unittest
import subprocess

TOPDIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
utils.set_search_paths(TOPDIR)
import modelcif.test  # noqa: F401   # Test should also be importable


class Tests(unittest.TestCase):
    def test_simple(self):
        """Exercise the modelcif.test basic install test"""
        subprocess.check_call([sys.executable,
                               os.path.join(TOPDIR, 'modelcif', 'test.py')])


if __name__ == '__main__':
    unittest.main()
