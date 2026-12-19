import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.agents_hub.db import connect
from scripts.agents_hub.ingest import ingest
from scripts.agents_hub.search import search
from scripts.agents_hub.vectors import index_vectors


class Tokenizer:
    def encode(self,text,add_special_tokens=False):
        return SimpleNamespace(offsets=[(i,i+1) for i in range(len(text))])


class Model:
    def embed(self,texts,batch_size=32):
        for text in texts:
            target=any(word in text.lower() for word in ('tunnel','encrypted','шифр','vpn'))
            yield ([1.,0.] if target else [0.,1.])+[0.]*382


@unittest.skipUnless(importlib.util.find_spec('sqlite_vec'),'Optional sqlite-vec is absent')
class VectorTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        source=self.root/'logs';source.mkdir()
        records=[{'type':'session_meta','payload':{'id':'target','cwd':'E:/Target'}},
                 {'type':'response_item','payload':{'type':'message','role':'user','content':'encrypted tunnel'}},
                 {'type':'response_item','payload':{'type':'message','role':'assistant','content':'gardening ordinary flowers'}}]
        (source/'a.jsonl').write_text('\n'.join(json.dumps(r) for r in records)+'\n')
        records[0]['payload']={'id':'other','cwd':'E:/Other'}
        (source/'b.jsonl').write_text('\n'.join(json.dumps(r) for r in records)+'\n')
        self.db=self.root/'db.sqlite'
        self.config=dict(database=str(self.db),sources=[str(source)],chunk_chars=600,chunk_overlap=100,batch_lines=10,max_record_bytes=10000)
        ingest(self.config)
        self.model_patch=patch('scripts.agents_hub.vectors.model_for',return_value=(Model(),Tokenizer(),'fake-test-profile'))
        self.model_patch.start()

    def tearDown(self):
        self.model_patch.stop();self.tmp.cleanup()

    def test_knn_filters_grouping_and_hybrid_fusion(self):
        result=index_vectors(self.config,max_seconds=0)
        self.assertEqual(result['indexed_messages'],4)
        rows=search(self.db,'шифрованный канал',mode='semantic',projects=['E:/Target'],categories=['user'])['results']
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['project'],'E:/Target')
        self.assertEqual(rows[0]['distance'],0)
        self.assertEqual(search(self.db,'tunnel',mode='semantic',engines=['zcode'])['results'],[])
        grouped=search(self.db,'tunnel',mode='semantic',group_threads=True)
        self.assertEqual(grouped['total'],2)
        selected=rows[0]
        collapsed=search(self.db,'tunnel',mode='hybrid',collapsed_threads={selected['session_id']:selected['id']})
        self.assertEqual(len([r for r in collapsed['results'] if r['session_id']==selected['session_id']]),1)
        self.assertEqual(search(self.db,'tunnel',mode='semantic',until='2020')['results'],[])

    def test_machine_and_author_apply_to_semantic_and_hybrid(self):
        con=connect(self.db)
        with con:con.execute("UPDATE files SET machine='archive' WHERE id=(SELECT min(id) FROM files)")
        con.close();indexed=index_vectors(self.config,max_seconds=0)
        self.assertEqual({r['machine']:r['messages_added'] for r in indexed['machine_results']},{'archive':2,'local':2})
        self.assertEqual(sum(r['units_added'] for r in indexed['machine_results']),indexed['units_added'])
        for mode in ('semantic','hybrid'):
            result=search(self.db,'tunnel',mode=mode,machines=['archive'],authors=['user'])['results']
            self.assertEqual(len(result),1)
            self.assertEqual((result[0]['machine'],result[0]['role']),('archive','user'))
            self.assertEqual(search(self.db,'tunnel',mode=mode,machines=[],authors=['agent'])['results'],[])

    def test_subagent_scope_applies_to_semantic_and_hybrid(self):
        con=connect(self.db)
        with con:con.execute("UPDATE sessions SET is_subagent=1,parent_session_id='codex:target' WHERE id='codex:other'")
        con.close();index_vectors(self.config,max_seconds=0)
        for mode in ('semantic','hybrid'):
            self.assertEqual(len(search(self.db,'tunnel',mode=mode)['results']),2)
            both=search(self.db,'tunnel',mode=mode,session_id='target',include_subagents=True)['results']
            self.assertEqual(len(both),4)
            self.assertEqual(search(self.db,'tunnel',mode=mode,include_subagents=True,exclude_sessions=['codex:target'])['results'],[])
            only=search(self.db,'tunnel',mode=mode,include_subagents=True,exclude_sessions=['codex:other'])['results']
            self.assertEqual({r['session_id'] for r in only},{'codex:target'})

    def test_changed_text_and_deleted_messages_invalidate_vectors(self):
        index_vectors(self.config,max_seconds=0)
        con=connect(self.db)
        with con:con.execute("UPDATE messages SET text='changed' WHERE id=1")
        self.assertEqual(con.execute('SELECT count(*) FROM semantic_units WHERE message_id=1').fetchone()[0],0)
        index_vectors(self.config,max_seconds=0)
        with con:con.execute('DELETE FROM messages WHERE id=1')
        self.assertEqual(con.execute('SELECT count(*) FROM semantic_units WHERE message_id=1').fetchone()[0],0)
        self.assertEqual(con.execute('SELECT count(*) FROM message_vectors').fetchone()[0],3)
        con.close()

    def test_partitioned_dates_are_exact_and_follow_timestamp_edits(self):
        con=connect(self.db)
        with con:
            con.execute("UPDATE messages SET timestamp=CASE WHEN role='user' THEN '2026-10-01T00:00:00.000+00:00' ELSE '2026-09-30T23:00:00.000+00:00' END")
        con.close()
        index_vectors(self.config,max_seconds=0)
        data=search(self.db,'tunnel',mode='semantic',since='2026-10-01T00:00:00Z')
        self.assertEqual(len(data['results']),2)
        self.assertTrue(all(r['role']=='user' for r in data['results']))
        from scripts.agents_hub import vectors
        vectors._search_cache.clear()
        with patch('scripts.agents_hub.vectors.DIRECT_LIMIT',0):
            partitioned=search(self.db,'tunnel',mode='semantic',since='2026-10-01T00:00:00Z')
        self.assertEqual([r['id'] for r in data['results']],[r['id'] for r in partitioned['results']])
        con=connect(self.db)
        self.assertEqual(con.execute('SELECT count(*) FROM message_vectors_date').fetchone()[0],4)
        with con:con.execute("UPDATE messages SET timestamp='2026-10-02T12:00:00.000+00:00' WHERE id=1")
        day=con.execute('SELECT v.day FROM message_vectors_date v JOIN semantic_units u ON u.id=v.rowid WHERE u.message_id=1').fetchone()[0]
        con.close()
        self.assertEqual(day,'2026-10-02')
        selected=search(self.db,'tunnel',mode='semantic',since='2026-10-02T00:00:00Z',until='2026-10-03T00:00:00Z')
        self.assertEqual([r['id'] for r in selected['results']],[1])

    def test_partition_backfill_resumes_without_reembedding(self):
        index_vectors(self.config,max_seconds=0)
        from scripts.agents_hub.vector_index import backfill
        con=connect(self.db)
        with con:
            con.execute('DELETE FROM message_vectors_date')
            con.execute("DELETE FROM semantic_profile WHERE key IN ('date_index_ready','date_index_cursor')")
        self.assertFalse(backfill(con,deadline=0))
        self.assertIsNone(con.execute("SELECT value FROM semantic_profile WHERE key='date_index_ready'").fetchone())
        self.assertTrue(backfill(con))
        self.assertEqual(con.execute('SELECT count(*) FROM message_vectors_date').fetchone()[0],4)
        with con:con.execute('DELETE FROM messages WHERE id=1')
        self.assertEqual(con.execute('SELECT count(*) FROM message_vectors_date').fetchone()[0],3)
        con.close()

    def test_queue_pagination_covers_tied_dates_beyond_batch(self):
        root=Path(self.config['sources'][0])
        records=[{'type':'session_meta','payload':{'id':'many','cwd':'E:/Many'}}]
        records.extend({'type':'response_item','timestamp':'2026-10-01T00:00:0'+str(i%3)+'Z',
                        'payload':{'type':'message','role':'user','content':'question '+str(i)}} for i in range(150))
        (root/'many.jsonl').write_text('\n'.join(json.dumps(r) for r in records)+'\n')
        ingest(self.config)
        result=index_vectors(self.config,max_seconds=0)
        self.assertEqual(result['indexed_messages'],154)
        self.assertEqual(result['status'],'completed')

    def test_empty_queue_skips_model_and_full_coverage_scan(self):
        index_vectors(self.config,max_seconds=0)
        with patch('scripts.agents_hub.vectors.model_for',side_effect=AssertionError('Model must stay unloaded')),patch('scripts.agents_hub.vectors.vector_status',side_effect=AssertionError('No history count scan')):
            result=index_vectors(self.config,max_seconds=0)
        self.assertTrue(result['idle']);self.assertEqual(result['units_added'],0)
        con=connect(self.db)
        with con:con.execute("UPDATE messages SET text='changed body' WHERE id=1")
        self.assertEqual(con.execute('SELECT count(*) FROM semantic_pending').fetchone()[0],1)
        con.close()
        self.assertEqual(index_vectors(self.config,max_seconds=0)['messages_added'],1)

    def test_claude_shared_history_one_vector_and_project_specific_context(self):
        source=self.root/'claude';source.mkdir()
        base=dict(type='assistant',sessionId='first',uuid='reply',cwd='E:/First',timestamp='2026-10-14T12:00:00Z',message=dict(id='api-shared',content=[dict(type='text',text='encrypted tunnel')],stop_reason='end_turn'))
        fork=dict(base,sessionId='fork',cwd='E:/Fork')
        (source/'a.jsonl').write_text(json.dumps(base)+'\n'+json.dumps(fork)+'\n')
        self.config['agents']={'claude':{'sources':[dict(id='claude',paths=[str(source)])]}}
        ingest(self.config);index_vectors(self.config,max_seconds=0)
        rows=search(self.db,'шифрованный канал',mode='semantic',engines=['claude'])['results']
        self.assertEqual(len(rows),1)
        selected=search(self.db,'шифрованный канал',mode='semantic',projects=['E:/Fork'])['results']
        self.assertEqual(len(selected),1);self.assertEqual(selected[0]['session_id'],'claude:fork')
        self.assertEqual(selected[0]['project'],'E:/Fork')

    def test_long_text_keeps_tail(self):
        con=connect(self.db)
        with con:con.execute("UPDATE messages SET text=? WHERE id=1",('ordinary '*40+'encrypted tunnel',))
        con.close()

    def test_deadline_resumes_at_next_committed_token_window(self):
        con=connect(self.db)
        with con:con.execute('UPDATE messages SET text=? WHERE id=1',('ordinary '*1500+'encrypted tunnel',))
        con.close()
        clock=[0]
        real_embed=Model().embed
        def advancing_embed(texts,batch_size=32):
            yield from real_embed(texts,batch_size)
            clock[0]=2
        with patch('scripts.agents_hub.vectors.time.monotonic',side_effect=lambda:clock[0]),patch.object(Model,'embed',side_effect=advancing_embed):
            first=index_vectors(self.config,max_seconds=1)
        self.assertEqual(first['status'],'paused')
        con=connect(self.db)
        self.assertGreater(con.execute('SELECT sum(next_ordinal) FROM semantic_work').fetchone()[0],0)
        con.close()
        second=index_vectors(self.config,max_seconds=0)
        self.assertEqual(second['status'],'completed')
        con=connect(self.db)
        self.assertEqual(con.execute('SELECT count(*) FROM semantic_work').fetchone()[0],0)
        self.assertEqual(con.execute('SELECT count(*) FROM semantic_units').fetchone()[0],con.execute('SELECT count(*) FROM message_vectors').fetchone()[0])
        con.close()
        index_vectors(self.config,max_seconds=0)
        con=connect(self.db)
        texts=[r[0] for r in con.execute('SELECT text FROM semantic_units WHERE message_id=1 ORDER BY ordinal')]
        self.assertIn('encrypted tunnel',texts[-1])
        self.assertEqual(con.execute('SELECT count(*) FROM semantic_work').fetchone()[0],0)
        con.close()


if __name__=='__main__':unittest.main()
