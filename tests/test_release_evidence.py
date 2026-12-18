import json
import tempfile
import unittest
from pathlib import Path
import knowledge


class ReleaseEvidence(unittest.TestCase):
    def test_version_order_and_availability(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/'release-files'
            folder.mkdir()
            (folder/('a'*64)).write_bytes(b'x')
            rows=[('cli-v1.9.0','atlas-linux-x64-v1.9.0.tar.gz'),
                  ('cli-v1.10.0','atlas-linux-x64-v1.10.0.tar.gz'),
                  ('cli-v1.9.0','atlas-linux-arm64-v1.9.0.tar.gz'),
                  ('gui-v1.9.0','atlas-linux-x64-v1.9.0.tar.gz'),
                  ('nightly','atlas-linux.zip'),
                  ('v1','atlas-linux.zip'),
                  ('cli-v2.0.0','atlas-linux-x64-v2.0.0.tar.gz')]
            data={str(i):dict(tag=tag,name=name,sha256='a'*64,size=1)
                  for i,(tag,name) in enumerate(rows)}
            data['6']['size']=2
            (folder/'index.json').write_text(json.dumps(data))
            records=knowledge.assets(root,'https://vault.test','sample/atlas')
            self.assertEqual(len(records),6)
            for tag,name in rows[:6]:
                record,=[line for line in records if '· '+tag+' | File '+name in line]
                self.assertIn('sample/atlas',record)
                if tag=='nightly':
                    self.assertNotIn('Latest',record)
                elif tag=='cli-v1.9.0' and 'x64' in name:
                    self.assertIn('Earlier',record)
                else:
                    self.assertIn('Latest',record)
            self.assertNotIn('2.0.0',str(records))
            pages=list(knowledge.release_pages(records,180))
            self.assertGreater(len(pages),1)
            self.assertEqual(sum(pages,[]),records)
            self.assertEqual(knowledge.title('releases-2'),'Saved release files · Part 2')

    def test_exact_target_and_hash_suffix(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            folder=path/'release-files'
            folder.mkdir()
            (folder/('a'*64)).write_bytes(b'x')
            name='weather_station_usb-v3.4.0-abcdef0.zip'
            (folder/'index.json').write_text(json.dumps({'asset':dict(
                name=name,tag='station-v3.4.0',size=1,sha256='a'*64)}))
            records=knowledge.assets(path,'https://vault.test','sample/weather',
                                      {'weather_station_usb':{'config.ini'},'weather_station':{'other.ini'}})
            self.assertIn('weather station USB',records[0])
            self.assertIn('config.ini',records[0])
            self.assertNotIn('other.ini',records[0])
            self.assertIn(name,records[0])
            self.assertIn('station-v3.4.0',records[0])

    def test_table_labels_and_incomplete_rows(self):
        source='| Product | Processor | Warning |\n| --- | --- | --- |\n| Beacon | Example chip | Check revision |\n| | Other chip | Unknown |'
        text=knowledge.table_evidence(source,'sample/maps','hardware.md')
        self.assertIn('Product = Beacon | Processor = Example chip | Warning = Check revision',text)
        self.assertIn('| | Other chip | Unknown |',text)
        self.assertNotIn('Processor = Other chip',text)
        self.assertEqual(knowledge.table_evidence('```\n'+source+'\n```','x','y'),'```\n'+source+'\n```')
