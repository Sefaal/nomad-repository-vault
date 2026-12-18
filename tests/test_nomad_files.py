import re
import unittest
from unittest.mock import patch

import knowledge
import nomad_files as nf
import reconciliation
import test_knowledge


class Topics(unittest.TestCase):
    setUp=test_knowledge.Knowledge.setUp
    fixture=test_knowledge.Knowledge.fixture

    def test_bundle_preserves_passages(self):
        header='Example project\n'
        text='\n'.join(f'## Chapter {i}\n'+'x'*1500 for i in range(84))
        packets=list(knowledge.split_files(header,['guide.md\n'+text+'\nArchived source link'],'guides'))
        self.assertEqual(len(packets),84)
        files=list(knowledge.bundles(header,packets))
        self.assertEqual(len(files),2)
        self.assertTrue(all(len(f.encode())<=65536 and f.startswith(header) for f in files))
        self.assertEqual('\n\n'.join(f[len(header):] for f in files),
                         '\n\n'.join(p[len(header):] for p in packets))

    def test_management(self):
        rid,path,rev=self.fixture()
        app=self.app
        dest='http://192.168.0.3:8080'
        origin='https://vault.test'
        with app.db() as c:
            knowledge.configure(c,rid,True)
        knowledge.scan(app.db,rid,path,'heads/main',rev,None)
        with app.db() as c:
            packets=[]
            knowledge.document(c,rid,origin,packets=packets)
            group,_,pending,_=knowledge.delivery(c,rid,'guides',packets,dest)
            latest=next(iter(pending))
            old='b'*64
            def record(key):
                name=f'vault-guides-{rid[:10]}-{key[:12]}.txt-0123456789ab.txt'
                c.execute('INSERT INTO submissions VALUES(?,?,?)',(rid,key,reconciliation.PREFIX+name))
                return dict(fileName=name,source='/app/storage/kb_uploads/'+name,
                            collection=group,active=True,isUserUpload=True,state='indexed')
            rows=[record(old),record(latest)]
        data=dict(id=[rid],scope=['guides'],operation=['retire'])
        def screen(**kw):
            return nf.manage(app.db,self.root,origin,dest,'token',{**data,**kw},app.AI_GATE)
        def preview():
            return re.search('name="confirm" value="([0-9a-f]+)"',screen())[1]
        def status(url,path,*args):
            return [] if path.endswith('active-jobs') else {'files':rows}
        with patch('coordination.read_status',side_effect=status),patch('nomad_files.change') as change:
            signature=preview()
            change.assert_not_called()
            rows[1]['active']=False
            self.assertIn('0 eligible',screen())
            screen(confirm=[signature],approve=['on'])
            change.assert_not_called()
            rows[1]['active']=True
            self.assertIn('1 of 1',screen(confirm=[signature],approve=['on']))
            change.assert_called_once_with(dest,rows[0]['source'],'retire')
            rows[0]['active']=False
            data['operation']=['prune']
            rows[1]['active']=False
            self.assertIn('0 eligible',screen())
            rows[1]['active']=True
            self.assertIn('1 of 1',screen(confirm=[preview()],approve=['on']))
            change.assert_called_with(dest,rows[0]['source'],'prune')
        with app.db() as c:
            self.assertEqual([r[0] for r in c.execute('SELECT digest FROM submissions')],[latest])

    def test_exclusions(self):
        rid='a'*32
        name=f'vault-help-{rid[:10]}-123456abcdef.txt-abcdefabcdef.txt'
        key='123456abcdef'+'f'*52
        row=dict(source='/app/storage/kb_uploads/'+name,fileName=name,active=False,state='indexed',
                 isUserUpload=True,collection=knowledge.collection_name('project','help',rid))
        def selected(rows,receipts):
            return nf.select(rows,receipts,{},'project',rid,'all','delete')[0]
        self.assertFalse(selected([row],{}))
        for rows in ([row,row],[dict(row,active=True)],[dict(row,collection='other')],
                     [dict(row,source='/app/storage/zim/'+name)],[dict(row,isUserUpload=False)],
                     [dict(row,state='queued')]):
            self.assertFalse(selected(rows,{name:key}))

    def test_transport(self):
        with patch('nomad_files.http.client.HTTPConnection') as client:
            conn=client.return_value
            resp=conn.getresponse.return_value
            resp.status=200
            resp.read.return_value=b'{"message":"ok"}'
            for op in ('enable','disable','retire','prune','delete'):
                nf.change('http://192.168.0.3:8080','/example',op)
                method,path,payload,_=conn.request.call_args.args
                if op in ('delete','prune'):
                    self.assertEqual((method,path),('DELETE','/api/rag/files'))
                    self.assertEqual(nf.json.loads(payload),dict(source='/example'))
                else:
                    self.assertEqual((method,path),('POST','/api/rag/files/active'))
                    self.assertEqual(nf.json.loads(payload),dict(source='/example',active=op=='enable'))
            resp.status=500
            with self.assertRaises(ValueError):
                nf.change('http://192.168.0.3:8080','/example','delete')

    def test_batch_progress(self):
        app=self.app
        data=dict(id=['a'*32],scope=['all'],operation=['disable'])
        events=[]
        changes=[(str(i),str(i),False) for i in range(475)]
        def screen():
            return nf.manage(app.db,self.root,'https://vault.test','http://192.168.0.3:8080',
                             'token',data,app.AI_GATE,lambda *a:events.append(a))
        with patch('nomad_files.plan',return_value=('project',changes,0)), \
                patch('coordination.read_status',return_value=[]) as jobs, \
                patch('nomad_files.time.monotonic',return_value=0) as clock, \
                patch('nomad_files.change') as send:
            preview=screen()
            self.assertIn('id="batch-progress"',preview)
            data.update(confirm=[re.search('name="confirm" value="([0-9a-f]+)"',preview)[1]],approve=['on'])
            send.side_effect=lambda *args: setattr(clock,'return_value',clock.return_value+0.0625)
            screen()
            self.assertEqual(send.call_count,475)
            self.assertEqual(events[0],(0,475,''))
            self.assertEqual(events[1],(4,475,''))
            self.assertEqual(events[-1][:2],(475,475))
            self.assertEqual(len(events),120)
            jobs.return_value=[{}]
            screen()
            self.assertEqual(events[-1][:2],(10,475))
            self.assertIn('Preview again',events[-1][2])
            send.side_effect=[None,TimeoutError()]
            screen()
            self.assertEqual(events[-1][:2],(1,475))
            self.assertIn('Stopped',events[-1][2])
