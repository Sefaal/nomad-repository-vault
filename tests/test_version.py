from pathlib import Path
import unittest

from dashboard import VERSION, page


class VersionFooter(unittest.TestCase):
    def test_pages_display_docker_version(self):
        dockerfile = (Path(__file__).parents[1] / 'Dockerfile').read_text()
        self.assertIn(f'LABEL org.opencontainers.image.version="{VERSION}"', dockerfile.splitlines())
        for home in (True, False):
            self.assertIn(f'<footer>Repository Vault v{VERSION}</footer>', page('Example', home=home))
