from unittest import TestCase
from unittest.mock import patch
from scripts import check_channel as registry
import io


class Channels(TestCase):
    def test_reject_wrong_channel_before_network(self):
        with patch.object(registry,'urlopen') as get:
            for tag,channel in [('0.8.0-preview','stable'),('1.0.0','preview'),('latest','stable')]:
                with self.assertRaises(ValueError):
                    registry.check(tag,channel,'sha256:'+'a'*64)
            get.assert_not_called()

    def test_both_tags_must_match_reviewed_digest(self):
        expected='sha256:'+'a'*64
        for pair,ok in [([expected,expected],True),([None,expected],False),
                        ([expected,'sha256:'+'b'*64],False),([None,None],False)]:
            with patch.object(registry,'urlopen',return_value=io.BytesIO(b'{"token":"fixture"}')),patch.object(
                    registry,'digest',side_effect=pair),patch('builtins.print'):
                self.assertEqual(registry.check('1.0.0','stable',expected),ok)
