import unittest
from unittest.mock import patch, Mock
import jobs
import knowledge
import test_dashboard
from vault import git

class Knowledge(unittest.TestCase):
    setUp=test_dashboard.DashboardTests.setUp
    request=test_dashboard.DashboardTests.request

    def fixture(self):
        rid='a'*32
        with self.app.db() as c:
            c.execute("INSERT INTO repos(id,url,last,status) VALUES(?,?,1,'Archived')",
                      (rid,'https://github.com/example/project'))
        path=self.root/'fixture'
        path.mkdir()
        git(path,'init','-b','main')
        (path/'variants').mkdir()
        (path/'variants/ikoka_stick_nrf.ini').write_text('[env:radio_usb]\npassword=forbidden')
        (path/'guide.md').write_text('Solar controller <script>')
        (path/'.hidden.md').write_text('forbidden')
        (path/'link.md').symlink_to('guide.md')
        git(path,'add','.')
        git(path,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','fixture')
        return rid,path,git(path,'rev-parse','HEAD').strip()

    def test_upgrade_unchanged_revision(self):
        rid,path,rev=self.fixture()
        db=self.app.db
        with db() as c:
            knowledge.configure(c,rid,True)
        args=(db,rid,path,"heads/main",rev,None)
        knowledge.scan(*args)
        with db() as c:
            c.execute("UPDATE repos SET index_format=1")
        with patch("knowledge.excerpt",wraps=knowledge.excerpt) as extract:
            knowledge.scan(*args)
            knowledge.scan(*args)
            self.assertEqual([call.args[1] for call in extract.call_args_list],["variants/ikoka_stick_nrf.ini"])

    def test_local(self):
        rid,path,rev=self.fixture()
        db=self.app.db
        args=(db,rid,path,'heads/main',rev,None)
        knowledge.scan(*args)
        with db() as c:
            self.assertFalse(jobs.search(c,'ikoka stick'))
        fields=dict(id=rid,csrf=self.app.TOKEN)
        self.assertEqual(self.request('/index-files',enabled='on',**fields)[0],303)
        knowledge.scan(*args)
        with db() as c:
            self.assertEqual(jobs.search(c,'ikoka stick')[0]['matched'],'variants/ikoka_stick_nrf.ini')
            self.assertTrue(jobs.search(c,'radio usb'))
            self.assertTrue(jobs.search(c,'solar controller'))
            body,digest=knowledge.document(c,rid,'https://vault.test')
            self.assertNotIn('forbidden',body)
            self.assertNotIn('link.md',body)
            targets,_=knowledge.document(c,rid,'https://vault.test',topic='targets')
            self.assertIn('variants ikoka stick NRF',targets)
            self.assertIn('radio USB',targets)
            self.assertNotIn('forbidden',targets)
            self.assertIn('&lt;script&gt;',knowledge.review(c,rid,'https://vault.test','token',''))
        (path/'guide.md').unlink()
        git(path,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-am','remove')
        with patch('knowledge.excerpt',side_effect=AssertionError):
            knowledge.scan(db,rid,path,'heads/main',git(path,'rev-parse','HEAD').strip(),None)
        with db() as c:
            self.assertFalse(jobs.search(c,'solar'))
        self.request('/index-files',**fields)
        with db() as c:
            self.assertFalse(jobs.search(c,'ikoka'))
            self.assertEqual(c.execute('SELECT count(*) FROM evidence').fetchone()[0],0)

    def test_send(self):
        rid,path,rev=self.fixture()
        with self.app.db() as c:
            knowledge.configure(c,rid,True)
        knowledge.scan(self.app.db,rid,path,'heads/main',rev,None)
        with self.app.db() as c:
            _,digest=knowledge.document(c,rid,'https://vault.test')
        self.app.AI_URL='http://192.168.0.3:8080'
        fields=dict(id=rid,csrf=self.app.TOKEN,digest=digest,topic="guides")
        with patch.object(self.app.Handler,'vault_origin',return_value='https://vault.test'),patch('knowledge.http.client.HTTPConnection') as client:
            conn=client.return_value
            conn.getresponse.return_value=Mock(status=202)
            conn.getresponse.return_value.read.return_value=b'{"jobId":"1","fileName":"test.txt"}'
            self.assertEqual(self.request('/send-index',**fields)[0],400)
            self.assertEqual(self.request('/send-index',approve='on',**dict(fields,digest='old'))[0],409)
            client.assert_not_called()
            def dispatch():
                knowledge.dispatch(self.app.db,self.root,self.app.AI_URL,self.app.AI_GATE)
            with self.app.AI_GATE.lock:
                self.assertEqual(self.request('/send-index',approve='on',**fields)[0],303)
                dispatch()
            client.assert_not_called()
            self.assertEqual(self.request('/send-index',approve='on',**fields)[0],409)
            self.assertEqual(self.request('/cancel-index',**fields)[0],303)
            self.assertEqual(self.request('/send-index',approve='on',**fields)[0],303)
            with patch('coordination.check',return_value=''):
                dispatch()
                dispatch()
            self.assertEqual(self.request('/send-index',approve='on',**fields)[0],409)
            conn.request.assert_called_once()
            self.assertEqual(conn.request.call_args.args[:2],('POST','/api/rag/upload'))
            from email.parser import BytesParser
            from email.policy import default
            content_type=conn.request.call_args.args[3]['Content-Type']
            payload=BytesParser(policy=default).parsebytes(
                f'Content-Type: {content_type}\r\n\r\n'.encode()+conn.request.call_args.args[2])
            collection,file=payload.iter_parts()
            self.assertEqual(collection.get_param('name',header='content-disposition'),'collection')
            self.assertEqual(collection.get_payload(decode=True),b'rv - project-aaaaaa - docs')
            self.assertEqual(file.get_param('name',header='content-disposition'),'file')
            self.assertTrue(file.get_filename().startswith('vault-guides-'))
            self.assertNotIn(b'forbidden',conn.request.call_args.args[2])

    def test_existing_collection_receipt(self):
        import hashlib,json
        rid,_,_=self.fixture()
        old=['https://nomad.test','repository vault - project-aaaaaa - faq','sample']
        key=hashlib.sha256(json.dumps(old).encode()).hexdigest()
        with self.app.db() as c:
            c.execute('INSERT INTO submissions VALUES(?,?,?)',(rid,key,'Submitted'))
            group,total,pending,blocked=knowledge.delivery(c,rid,'help',['sample','next'],old[0])
            self.assertEqual(group,'rv - project-aaaaaa - faq')
            self.assertEqual(list(pending.values()),['next'])

    def test_active_file_progress(self):
        rid,_,_=self.fixture()
        name=f'vault-guides-{rid[:10]}-123456abcdef.txt-abcdef.txt'
        job=dict(fileName=name,status='processing',progress=43)
        with self.app.db() as c:
            self.assertFalse(knowledge.active_files(c,rid,[job]))
            c.execute('INSERT INTO submissions VALUES(?,?,?)',(rid,'digest',
                      'Submitted to NOMAD. Check Knowledge Base for completion · '+name))
            self.assertIn('43% of current file',knowledge.active_files(c,rid,[job])['guides'])
            self.assertFalse(knowledge.active_files(c,rid,[dict(job,fileName='other.txt')]))

    @patch("knowledge.BUNDLE_BYTES", 1)  # Exercise the multi-file queue with small fixtures.
    def test_reconcile_and_restore(self):
        import reconciliation as rc
        rid,path,rev=self.fixture()
        app=self.app
        dest=app.AI_URL='http://192.168.0.3:8080'
        origin='https://vault.test'
        self.addCleanup(rc.invalidate,dest)
        with app.db() as c:
            knowledge.configure(c,rid,True)
        knowledge.scan(app.db,rid,path,'heads/main',rev,None)
        with app.db() as c:
            c.execute("UPDATE evidence SET excerpt=? WHERE path='guide.md'",
                      ('\n'.join(f'## Chapter {i}\n'+'x'*1500 for i in range(84)),))
            files=[]
            _,digest=knowledge.document(c,rid,origin,packets=files)
            keys=list(knowledge.delivery(c,rid,'guides',files,dest)[2])
            self.assertEqual(len(keys),84)
            names=['vault-guides-'+rid[:10]+'-'+key[:12]+'.txt' for key in keys]
            c.executemany('INSERT INTO submissions VALUES(?,?,?)',
                [(rid,k,rc.PREFIX+n) for k,n in zip(keys,names)])
        rows=[dict(source='/uploads/'+n,state='indexed',active=True) for n in names[:72]+['vault-old.txt']]
        fields=dict(id=rid,csrf=app.TOKEN,topic='guides',digest=digest,approve='on',
                    selection=rc.signature(dict(zip(keys[72:],names[72:]))))
        def render():
            with app.db() as c:
                return knowledge.review(c,rid,origin,'token',dest)
        with patch('coordination.read_status',side_effect=lambda url,p,*a: {'files':rows} if p.endswith('/files') else []),patch.object(app.Handler,'vault_origin',return_value=origin):
            rc.refresh(dest,True)
            self.assertNotIn('Retry missing files',render())
            rc.refresh(dest,True)
            page=render()
            self.assertIn('72 of 84 indexed in NOMAD',page)
            self.assertIn('12 missing',page)
            self.assertIn('Retry missing files',page)
            rows.append(dict(source=names[72],state='indexed',active=True))
            self.assertEqual(self.request('/retry-missing',**fields)[0],409)
            rows.pop()
            rc.refresh(dest,True)
            rc.refresh(dest,True)
            self.assertEqual(self.request('/retry-missing',**fields)[0],303)
            self.assertEqual(self.request('/retry-missing',**fields)[0],409)
        with patch('knowledge.upload',return_value='Submitted') as upload,patch('coordination.check',return_value=''):
            app.run_topic(lambda:knowledge.dispatch(app.db,self.root,dest,app.AI_GATE))
            self.assertEqual([x.args[2] for x in upload.call_args_list],keys[72:])

    def test_inventory_guardrails(self):
        import reconciliation as rc
        dest='http://192.168.0.4:8080'
        self.addCleanup(rc.invalidate,dest)
        rows=[dict(source='vault-a',state='indexed',active=False),dict(source='vault-b',state='failed')]
        with patch('coordination.read_status',side_effect=[{'files':rows},[dict(fileName='vault-c')],{'files':[]},[],TimeoutError()]):
            self.assertEqual(rc.refresh(dest,True),{'vault-a':'inactive','vault-b':'failed','vault-c':'processing'})
            self.assertIsNone(rc.refresh(dest,True))
            self.assertIsNone(rc.refresh(dest,True))
            self.assertFalse(rc.compare({'one':'vault-a'},rc.snapshot(dest))[1])

    @patch("knowledge.BUNDLE_BYTES", 1)  # Exercise the multi-file queue with small fixtures.
    def test_topic_files(self):
        rid,path,rev=self.fixture()
        app=self.app
        with app.db() as c:
            knowledge.configure(c,rid,True)
        knowledge.scan(app.db,rid,path,'heads/main',rev,None)
        origin='https://vault.test'
        dest='https://nomad.test'
        with app.db() as c:
            c.execute("UPDATE evidence SET excerpt=? WHERE repo=? AND path='guide.md'",
                      ('## Apples\n'+'x'*2500+'\nKeep dry\n```\n# example\n```\n## Pears\nCool',rid))
            files=[]
            _,digest=knowledge.document(c,rid,origin,packets=files)
            self.assertEqual(len(files),2)
            self.assertTrue(all('guide.md' in x and rev in x for x in files))
            c.execute('INSERT INTO outbox VALUES(?,?,?,?,?)',(rid,'guides',digest,origin,dest))
        with patch('coordination.check',return_value=''),patch('knowledge.upload',return_value='Submitted') as upload:
            with app.db() as c:
                self.assertIn('Queued in Vault · #1',knowledge.review(c,rid,origin,'token',dest))
            for count in (1,2):
                knowledge.dispatch(app.db,self.root,dest,app.AI_GATE)
                self.assertEqual(upload.call_count,count)
                self.assertEqual(app.AI_GATE.status(dest)["state"],"Online" if count==1 else "Cooldown")
                with app.db() as c:
                    page=knowledge.review(c,rid,origin,'token',dest)
                    self.assertIn(f'{count} of 2 files submitted',page)
                    self.assertIn(f'{50*count}% submitted',page)
                    self.assertEqual('Cancel indexing' in page,count==1)
                    self.assertEqual('Indexing in progress' in page,count==1)
            with app.db() as c:
                changed=[x.replace(rev,'123').replace('Cool','Cold') for x in files]
                self.assertEqual(len(knowledge.delivery(c,rid,'guides',changed,dest)[2]),1)
                self.assertEqual(len(knowledge.delivery(c,rid,'guides',changed,origin)[2]),2)
        for topic in knowledge.TOPICS:
            group=knowledge.collection_name('Team/'+'ABC'*40,topic,rid)
            self.assertLessEqual(len(group),40)
            self.assertTrue(group.startswith('rv - '+('abc'*5)))
            self.assertEqual(group,group.lower())

    def test_manifest_names_and_privacy(self):
        cases=[
            ('package.json','{"dependencies":{"maps":"https://forbidden.invalid"},"scripts":{"run":"forbidden"}}','maps'),
            ('requirements.txt','-i https://forbidden.invalid\nrequests[security]==2','requests'),
            ('Cargo.toml','[dependencies]\nserde={git="forbidden"}','serde'),
            ('go.mod','require (\n example.org/maps v1.0.0\n)','example.org/maps'),
            ('pyproject.toml','[project]\ndependencies=["numpy>=1"]','numpy')]
        for name,text,expected in cases:
            self.assertEqual(knowledge.packages(text,name),expected)

    def test_topics_and_upgrade(self):
        rid,path,rev=self.fixture()
        db=self.app.db
        with db() as c:
            knowledge.configure(c,rid,True)
            c.execute("INSERT INTO evidence VALUES(?,?,?,?)",
                      (rid,'guide.md',git(path,'rev-parse','HEAD:guide.md').strip(),'stale'))
        (path/'FAQ.md').write_text('# Help\n'+'Introduction. '*3200+'\n## Recovery\nRestore the map cache.')
        (path/'package.json').write_text('{"dependencies":{"tiles":"1.0"}}')
        git(path,'add','.')
        git(path,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','more')
        knowledge.scan(db,rid,path,'heads/main',git(path,'rev-parse','HEAD').strip(),None)
        folder=path/'release-files'
        folder.mkdir()
        (folder/('f'*64)).write_bytes(b'x')
        (folder/'index.json').write_text('{"asset":{"name":"maps.zip","tag":"v1","size":1,"sha256":"'+'f'*64+'"}}')
        with db() as c:
            docs={t:body for t,body,d in knowledge.documents(c,rid,'https://vault.test',path)}
            self.assertEqual(set(docs),set(knowledge.TOPICS))
            self.assertIn('Solar controller',docs['guides'])
            self.assertIn('Restore the map cache',docs['help'])
            self.assertIn('tiles',docs['packages'])
            self.assertIn('maps.zip',docs['releases'])
            self.assertNotIn('maps.zip',docs['guides'])
            self.assertNotIn('forbidden',str(docs))
            self.assertIn('file=FAQ.md',docs['help'])
            self.assertIn('radio USB',docs['targets'])
            (folder/('f'*64)).unlink()
            self.assertFalse(knowledge.assets(path,'https://vault.test'))

    def test_ai_notes(self):
        import enrichment
        rid,path,rev=self.fixture()
        app=self.app
        db=app.db
        with db() as c:
            knowledge.configure(c,rid,True)
        knowledge.scan(db,rid,path,'heads/main',rev,None)
        settings=Mock(setup=False)
        settings.catalog.get.return_value=dict(names=['small'],offline=False)
        origin='http://192.168.0.3:8080'
        def tick():
            enrichment.process(db,settings,origin,self.root)
        with patch('assistant_jobs.call') as request:
            tick()
            request.assert_not_called()
            with db() as c:
                standard,old=knowledge.document(c,rid,'https://vault.test')
                enrichment.configure(c,rid,'small')
            settings.catalog.get.return_value['offline']=True
            tick()
            request.assert_not_called()
            with db() as c:
                self.assertEqual(knowledge.document(c,rid,'https://vault.test')[1],old)
                self.assertIn('AI unavailable',knowledge.review(c,rid,'https://vault.test','token',origin))
                enrichment.queue(c,rid)
            settings.catalog.get.return_value['offline']=False
            request.return_value={'message':{'content':'Solar <script> overview'}}
            for _ in range(4):
                tick()
                with db() as c:
                    enrichment.queue(c,rid)
            self.assertEqual(request.call_count,3)
            for call in request.call_args_list:
                self.assertEqual(call.args[1],'chat')
                sample=call.args[2]['messages'][1]['content']
                self.assertNotIn('vault.invalid',sample)
                self.assertLessEqual(len(sample),12000)
            with db() as c:
                body,digest=knowledge.document(c,rid,'https://vault.test')
                self.assertIn(standard,body)
                self.assertNotEqual(digest,old)
                rendered=knowledge.review(c,rid,'https://vault.test','token',origin)
                self.assertIn('Solar &lt;script&gt; overview',rendered)
                self.assertIn('aria-describedby="wait-guides"',rendered)
                self.assertIn('id="wait-guides"',rendered)
                self.assertLess(rendered.index('Send Documentation'),rendered.index('Review document ·'))
                c.execute("UPDATE evidence SET excerpt='new' WHERE path='guide.md'")
                self.assertNotIn('AI overview',knowledge.document(c,rid,'https://vault.test')[0])
            tick()
            self.assertEqual(request.call_count,4)
            with db() as c:
                knowledge.configure(c,rid,False)
                self.assertFalse(c.execute('SELECT * FROM topic_notes').fetchall())
            tick()
            self.assertEqual(request.call_count,4)

    def test_disable_while_generating(self):
        import enrichment
        rid,path,rev=self.fixture()
        db=self.app.db
        with db() as c:
            knowledge.configure(c,rid,True)
            enrichment.configure(c,rid,'small')
        knowledge.scan(db,rid,path,'heads/main',rev,None)
        settings=Mock(setup=False)
        settings.catalog.get.return_value=dict(names=['small'],offline=False)
        def disable(*args):
            with db() as c:
                enrichment.configure(c,rid,'')
            return 'discard this note'
        with patch('enrichment.generate',side_effect=disable) as generate:
            enrichment.process(db,settings,'http://192.168.0.3:8080',self.root)
            generate.assert_called_once()
        with db() as c:
            self.assertFalse(c.execute('SELECT * FROM topic_notes').fetchall())

    def test_repository_model_controls(self):
        rid,path,rev=self.fixture()
        app=self.app
        app.AI_URL='http://192.168.0.3:8080'
        fields=dict(csrf=app.TOKEN,id=rid)
        with app.db() as c:
            knowledge.configure(c,rid,True)
        knowledge.scan(app.db,rid,path,'heads/main',rev,None)
        with patch.object(app.SETTINGS.catalog,'get',return_value={'names':['small'],'offline':False}):
            self.assertEqual(self.request('/enhance',enabled='on',model='unknown',**fields)[0],409)
            self.assertEqual(self.request('/enhance',enabled='on',model='small',**fields)[0],303)
        with app.db() as c:
            self.assertEqual(c.execute('SELECT enhance_model FROM repos').fetchone()[0],'small')
            self.assertFalse(app.SETTINGS.values['model'])
        self.assertEqual(self.request('/enhance',**fields)[0],303)
        with app.db() as c:
            self.assertEqual(tuple(c.execute('SELECT enhance_model,deep_index FROM repos').fetchone()),('',1))

    def test_section_boundaries(self):
        import enrichment
        text='owner/project — Guides\nowner/project — guide.md\n'+('測試 '*4000)+'LAST'
        chunks=list(enrichment.sections(text))
        self.assertGreater(len(chunks),5)
        self.assertTrue(all(len(x.encode())<=3200 and 'guide.md' in x for x in chunks))
        self.assertEqual(sum(x.count('測試') for x in chunks),4000)
        self.assertTrue(chunks[-1].endswith('LAST'))

    def test_regenerate_resume_and_retry(self):
        import enrichment
        rid,path,rev=self.fixture()
        app=self.app
        app.AI_URL='http://192.168.0.3:8080'
        with app.db() as c:
            knowledge.configure(c,rid,True)
        knowledge.scan(app.db,rid,path,'heads/main',rev,None)
        with app.db() as c:
            c.execute("UPDATE evidence SET excerpt=? WHERE path='guide.md'",('a'*3100+'\n'+'b'*2900,))
            enrichment.configure(c,rid,'small')
        settings=Mock(setup=False)
        settings.catalog.get.return_value=dict(names=['small'],offline=False)
        def reset(topic):
            with app.db() as c:
                epoch=c.execute('SELECT enhance_epoch FROM repos').fetchone()[0]
            return self.request('/regenerate',id=rid,csrf=app.TOKEN,topic=topic,epoch=epoch)[0]
        def tick():
            enrichment.process(app.db,settings,app.AI_URL,self.root)
        def render():
            with app.db() as c:
                return knowledge.review(c,rid,'https://vault.test','token',app.AI_URL)
        with patch('enrichment.generate',side_effect=['first',TimeoutError(),'last']) as generate:
            with patch("coordination.check",return_value=""):
                self.assertEqual(enrichment.process(app.db,settings,app.AI_URL,self.root,app.AI_GATE),0)
                self.assertTrue(app.AI_GATE.status(app.AI_URL)["ready"])
            self.assertIn('1 of 2 sections complete',render())
            with patch('knowledge.delivery',return_value=('example',82,dict.fromkeys(range(82)),{})):
                self.assertIn('0 of 82 files submitted · 82 remaining',render())
            with app.db() as c:
                enrichment.queue(c,rid)
            tick()
            self.assertIn('1 awaiting retry',render())
            self.assertEqual(reset('retry'),303)
            tick()
            self.assertEqual(generate.call_count,3)
            self.assertIn('2 of 2 sections complete',render())
            self.assertIn('first\n\nlast',render())
            self.assertIn('Last generated',render())
        self.assertEqual(reset('releases'),400)
        self.assertEqual(reset('targets'),409)
        with app.db() as c:
            c.execute('UPDATE repos SET enhance_due=NULL')
        self.assertEqual(reset('targets'),303)
        self.assertIn('2 of 2 sections complete',render())
        with app.db() as c:
            c.execute('UPDATE repos SET enhance_due=NULL')
        self.assertEqual(reset('guides'),303)
        self.assertIn('0 of 2 sections complete',render())
        with app.db() as c:
            c.execute('UPDATE repos SET enhance_due=NULL')
        self.assertEqual(reset('all'),303)
        with app.db() as c:
            self.assertFalse(c.execute('SELECT * FROM section_notes').fetchall())

    def test_previous_consent_does_not_expand(self):
        import enrichment
        rid,path,rev=self.fixture()
        with self.app.db() as c:
            knowledge.configure(c,rid,True)
            c.execute("UPDATE repos SET enhance_model='small',enhance_due=0")
        knowledge.scan(self.app.db,rid,path,'heads/main',rev,None)
        with patch('enrichment.generate') as generate:
            enrichment.process(self.app.db,Mock(setup=False),'http://192.168.0.3:8080',self.root)
            generate.assert_not_called()
        with self.app.db() as c:
            self.assertIn('Previous notes kept',knowledge.review(c,rid,'https://vault.test','token','http://192.168.0.3:8080'))

    def test_resume_73_of_86(self):
        import enrichment
        rid,path,rev=self.fixture()
        db=self.app.db
        origin='http://192.168.0.3:8080'
        settings=Mock(setup=False)
        settings.catalog.get.return_value=dict(names=['small'],offline=False)
        with db() as c:
            knowledge.configure(c,rid,True)
            enrichment.configure(c,rid,'small')
        knowledge.scan(db,rid,path,'heads/main',rev,None)
        with db() as c:
            c.execute("UPDATE evidence SET excerpt=? WHERE path='guide.md'",
                      ('\n'.join(str(i).zfill(2)+'a'*2900 for i in range(86)),))
            body,_=knowledge.document(c,rid,'https://vault.test')
            parts,_=enrichment.plan(c,rid,'guides','small',enrichment.source(body))
            self.assertEqual(len(parts),86)
            for key in list(parts)[:73]:
                c.execute("INSERT INTO section_notes(repo,topic,key,note,generated) VALUES(?,?,?,?,1)",
                          (rid,'guides',key,'cached'))
            c.execute('UPDATE repos SET enhance_due=NULL')
            page=knowledge.review(c,rid,'https://vault.test','token',origin)
            self.assertIn('73 of 86',page)
            self.assertIn('Resume AI notes',page)
            epoch=c.execute('SELECT enhance_epoch FROM repos').fetchone()[0]
        self.app.AI_URL=origin
        self.assertEqual(self.request('/regenerate',id=rid,csrf=self.app.TOKEN,topic='resume-guides',epoch=epoch)[0],303)
        with db() as c:
            stamp=knowledge.review_stamp(c,rid)
        with patch('enrichment.generate',side_effect=TimeoutError):
            enrichment.process(db,settings,origin,self.root)
        with db() as c:
            self.assertNotEqual(stamp,knowledge.review_stamp(c,rid))
            self.assertIn('AI request timed out',knowledge.review(c,rid,'https://vault.test','token',origin))
            enrichment.migrate(c)
            epoch=c.execute('SELECT enhance_epoch FROM repos').fetchone()[0]
            enrichment.reset(c,rid,'retry',epoch)
        with patch('enrichment.generate',return_value='new note') as generate:
            for _ in range(13):
                enrichment.process(db,settings,origin,self.root)
                with db() as c:
                    c.execute('UPDATE repos SET enhance_due=0')
            self.assertEqual([call.args[-1] for call in generate.call_args_list],list(parts.values())[73:])
        with db() as c:
            self.assertIn('86 of 86',knowledge.review(c,rid,'https://vault.test','token',origin))

    def test_queued_document_changes(self):
        rid,path,rev=self.fixture()
        app=self.app
        app.AI_URL='http://192.168.0.3:8080'
        with app.db() as c:
            knowledge.configure(c,rid,True)
        knowledge.scan(app.db,rid,path,'heads/main',rev,None)
        with app.db() as c:
            _,digest=knowledge.document(c,rid,'https://vault.test')
            c.execute("INSERT INTO outbox VALUES(?,?,?,?,?)",(rid,'guides',digest,'https://vault.test',app.AI_URL))
            c.execute("UPDATE evidence SET excerpt='changed' WHERE path='guide.md'")
        with patch('coordination.check',return_value=''),patch('knowledge.upload') as upload:
            knowledge.dispatch(app.db,self.root,app.AI_URL,app.AI_GATE)
            upload.assert_not_called()
        with app.db() as c:
            self.assertFalse(c.execute('SELECT * FROM outbox').fetchall())

class ConfigurationEvidence(unittest.TestCase):
    def test_transport_evidence(self):
        data=b"""[env:Board_12_client_usb]
build_flags =
  -D ENABLE_USB_INTERFACE
  -D PASSWORD=hidden -DAPI_TOKEN=private
  -D USE_WIFI=0
  ; -D ENABLE_BLE
[env:Board_12_client_ble]
build_flags = -DBLE_PIN_CODE=123456 -DBLE_ENABLED=1
other =
  -D USE_ETHERNET
"""
        saved=knowledge.excerpt(data,'platformio.ini')
        self.assertEqual(saved.splitlines(),['env:Board_12_client_usb\tENABLE_USB_INTERFACE',
                                              'env:Board_12_client_ble\tBLE_ENABLED'])
        output=knowledge.targets('platformio.ini',saved)
        self.assertIn('Board12 client BLE',output)
        self.assertIn('Bluetooth Low Energy',output)
        self.assertIn('target Board_12_client_usb',output)
        self.assertNotIn('123456',output)

    def test_grouped_config(self):
        envs=[f'env:board_{n}_{kind}' for n in range(30) for kind in ('usb','ble')]
        body=knowledge.targets('project.ini','\n'.join(envs))
        files=list(knowledge.split_files('owner/project\n',['project.ini\n'+body+'\nArchived source link'],'targets'))
        self.assertGreater(len(files),1)
        for file in files:
            self.assertLessEqual(len(file.encode()),2800)
            self.assertTrue(file.startswith('owner/project\nproject.ini\n'))
            self.assertTrue(file.endswith('Archived source link'))
        for env in envs:
            self.assertEqual(''.join(files).count('target '+env[4:]+')'),1)
