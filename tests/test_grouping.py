import unittest
import knowledge
import reconciliation
import time


class Grouping(unittest.TestCase):
    def test_same_source(self):
        parts=['A.md\n## One\nNote\n## Two\nWarning\nArchived source link','B.md\n## Other\nValue']
        files=list(knowledge.split_files('heading\n',parts,'help'))
        self.assertEqual(len(files),2)
        self.assertIn('Warning',files[0])
        self.assertEqual(files[1].count('Value'),1)

    def test_padding_and_fences(self):
        table='| Name    | Unit |\n|:---|---:|\n| A  B    |  10 |\n'
        fenced='```\n'+table+'```\n'
        self.assertEqual(knowledge.compact_rows(fenced),fenced)
        self.assertIn('| A  B | 10 |',knowledge.compact_rows(table))
        chunks=list(knowledge.grouped_sections('# Heading\n'+table+'| Data | 20 |\n'*100,250))
        self.assertGreater(len(chunks),1)
        self.assertTrue(all('| Name | Unit |' in chunk for chunk in chunks))
        self.assertEqual(sum(chunk.count('Data') for chunk in chunks),100)

    def test_pending(self):
        records={'a':'indexed'}
        snap=(time.monotonic(),records,records,'now')
        def panel(ready):
            return reconciliation.panel({'1':'a','2':'b'},snap,2,'id','help','digest','csrf',ready)
        self.assertIn('awaiting confirmation',panel(False))
        self.assertIn('Retry missing files',panel(True))
        records['other']='processing'
        self.assertNotIn('Retry missing files',panel(True))

    def test_contextual_export(self):
        source="""### 3.4. Levels
**Warning: Check the input rating.**

| Model | Input (V) | Output | Notes |
|---|---|---|---|
| Alpha-21 | 3 V | 2 W | Maximum |
| Beta-12 | 5 V | 1 W | See label |
| | 4 V | unknown | incomplete |

### 4.1. Timing
| Mode | Delay |
|---|---|
| Slow | 9 ms |"""
        labelled=knowledge.table_evidence(source,'sample/tools','notes.md')
        parts=['sample/tools — notes.md\n'+labelled+'\nArchived source link']
        files=list(knowledge.split_files('Project\n',parts,'help','Generated example'))
        self.assertIn('AI-generated notes',files[-1])
        self.assertNotIn('Generated example',files[0])
        text='\n'.join(files)
        for model,value in [('Alpha-21','3 V'),('Beta-12','5 V')]:
            row=next(line for line in text.splitlines() if model in line)
            for part in ('FAQ 3.4','Input (V): '+value,'Warning: Check','notes.md'):
                self.assertIn(part,row)
        self.assertIn('| | 4 V | unknown | incomplete |',text)
        timing=next(line for line in text.splitlines() if '9 ms' in line)
        self.assertIn('FAQ 4.1',timing)
        self.assertNotIn('Warning',timing)
        fenced='```\n'+labelled+'\n```'
        self.assertEqual(knowledge.retrieval_rows(fenced,'sample/tools — notes.md','guides'),fenced)
