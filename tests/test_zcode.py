import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.agents_hub.ingest import ingest
from scripts.agents_hub.search import context,search,read_message


class ZcodeTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.source=self.root/'zcode.sqlite'
        self.db=self.root/'index.sqlite'
        self.config=dict(database=str(self.db),sources=[],chunk_chars=600,chunk_overlap=100,batch_lines=10,max_record_bytes=100000,
                         zcode=dict(database=str(self.source),rollout_sources=[str(self.root/'rollout')]))
        self.src=sqlite3.connect(self.source)
        self.src.executescript('''CREATE TABLE session(id TEXT,directory TEXT,time_created INTEGER);
        CREATE TABLE message(id TEXT,session_id TEXT,time_created INTEGER,time_updated INTEGER,data TEXT);
        CREATE TABLE part(id TEXT,message_id TEXT,session_id TEXT,time_created INTEGER,time_updated INTEGER,data TEXT);
        CREATE TABLE turn_usage(turn_id TEXT,session_id TEXT,user_message_id TEXT,status TEXT,started_at INTEGER,completed_at INTEGER);
        CREATE TABLE model_usage(assistant_message_id TEXT,turn_id TEXT);''')
        for s in ('one','two'):
            self.src.execute('INSERT INTO session VALUES(?,?,?)',(s,'E:/'+s,1760000000000))
            self.add(s+'-u',s,'user','question '+s,turn=s+'-turn')
            self.add(s+'-a',s,'assistant','answer '+s,turn=s+'-turn')
            self.src.execute('INSERT INTO turn_usage VALUES(?,?,?,?,?,?)',(s+'-turn',s,s+'-u','completed',1760000000000,1760000000100))
        self.src.commit()

    def add(self,id,session,role,text,turn='',kind='text',origin=None):
        data={'role':role,'anchor':{'turnId':turn},'finish':'stop' if role=='assistant' else ''}
        if origin:data['semantics']={'origin':origin,'kind':'todo_reminder'}
        self.src.execute('INSERT INTO message VALUES(?,?,?,?,?)',(id,session,1760000000000,1,json.dumps(data)))
        self.src.execute('INSERT INTO part VALUES(?,?,?,?,?,?)',(id+'-part',id,session,1760000000000,1,json.dumps({'type':kind,'text':text})))

    def tearDown(self):
        self.src.close();self.tmp.cleanup()

    def test_parent_id_marks_subagent(self):
        self.src.execute('ALTER TABLE session ADD COLUMN parent_id TEXT')
        self.src.execute("UPDATE session SET parent_id='one' WHERE id='two'");self.src.commit()
        ingest(self.config)
        self.assertEqual(len(search(self.db,'answer')['results']),1)
        self.assertEqual(len(search(self.db,'answer',include_subagents=True)['results']),2)

    def test_mutable_parts_are_updated_without_duplicate_and_source_is_untouched(self):
        before=self.source.read_bytes()
        ingest(self.config)
        self.assertEqual(before,self.source.read_bytes())
        self.assertEqual(ingest(self.config)['messages_added'],0)
        result=search(self.db,'answer one')['results'][0]
        self.assertEqual(result['agent'],'zcode')
        self.assertEqual(result['channel'],'final')
        self.assertEqual(search(self.db,'answer',engines=['codex'])['results'],[])
        self.assertEqual(search(self.db,'answer',engines=[])['results'],[])
        self.assertEqual(len(search(self.db,'answer',engines=['zcode'])['results']),2)
        self.assertTrue(result['source_ref'].startswith('SQLite'))
        self.src.execute('UPDATE part SET data=?,time_updated=2 WHERE id=?',(json.dumps({'type':'text','text':'replacement answer'}),'one-a-part'))
        self.src.commit();ingest(self.config)
        self.assertEqual(search(self.db,'answer one')['results'],[])
        updated=search(self.db,'replacement')['results'][0]
        self.assertEqual(updated['id'],result['id'])
        self.assertEqual(read_message(self.db,updated['id'])['agent'],'zcode')

    def test_unchanged_database_skips_reparse_but_wal_change_is_imported(self):
        self.src.execute('PRAGMA journal_mode=WAL')
        first=ingest(self.config)
        self.assertEqual(next(r for r in first['source_results'] if r['agent']=='zcode')['new_files'],1)
        with patch('scripts.agents_hub.zcode.import_database',side_effect=AssertionError('Unchanged database should not be reparsed')):
            self.assertTrue(ingest(self.config)['zcode_database_unchanged'])
        self.src.execute('UPDATE part SET data=? WHERE id=?',(json.dumps({'type':'text','text':'changed in WAL'}),'one-a-part'))
        self.src.commit();changed=ingest(self.config)
        self.assertEqual(next(r for r in changed['source_results'] if r['agent']=='zcode')['changed_files'],1)
        self.assertEqual(len(search(self.db,'changed in WAL')['results']),1)

    def test_context_is_confined_to_session_and_runtime_reminders_are_not_users(self):
        self.add('reminder','one','user','runtime secret',origin='agent_runtime');self.src.commit()
        ingest(self.config)
        id=search(self.db,'question one')['results'][0]['id']
        rows=context(self.db,id,authors=['user','agent'],types=[])['messages']
        self.assertTrue(all(r['session_id']=='zcode:one' for r in rows))
        self.assertEqual(search(self.db,'runtime',categories=['user'])['results'],[])
        final=context(self.db,id,authors=['user','agent'],types=['final'])['messages']
        self.assertEqual([r['text'] for r in final],['answer one'])

    def test_rollout_deduplicates_request_ids_and_skips_repeated_full_history(self):
        folder=self.root/'rollout';folder.mkdir()
        base={'sessionId':'one','turnId':'missing-turn','requestId':'req','startedAt':'2026-10-13T10:00:00Z',
              'request':{'headers':{'Authorization':'private credential'},'messages':[{'role':'system','content':'sdk system'},{'role':'user','content':'old history'},{'role':'assistant','content':'old answer'},{'role':'user','content':'missing question'}]},
              'response':{'text':'missing final','reasoningText':'missing thought','finishReason':'stop'}}
        for name in ('a','b'):(folder/('model-io-sess_'+name+'.jsonl')).write_text(json.dumps(base)+'\n',encoding='utf-8')
        covered=dict(base,requestId='covered',turnId='one-turn',response={'text':'duplicate mirror'})
        with (folder/'model-io-sess_a.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(covered)+'\n')
        ingest(self.config)
        self.assertEqual(len(search(self.db,'missing final')['results']),1)
        for query in ('private credential','sdk system','old history','duplicate mirror'):
            self.assertEqual(search(self.db,query)['results'],[])
        self.assertEqual(ingest(self.config)['messages_added'],0)

    def test_modelio_retry_replaces_error_and_old_backup_cannot_overwrite_final(self):
        folder=self.root/'rollout';folder.mkdir()
        path=folder/'model-io-sess_retry.jsonl'
        error=dict(sessionId='one',turnId='missing',requestId='retry',startedAt='2026-10-13T10:00:00Z',response={})
        final=dict(error,completedAt='2026-10-13T10:01:00Z',response={'text':'retried final answer','finishReason':'stop'})
        path.write_text(json.dumps(error)+'\n',encoding='utf-8');ingest(self.config)
        with path.open('a',encoding='utf-8') as f:f.write(json.dumps(final)+'\n')
        ingest(self.config)
        self.assertEqual(len(search(self.db,'retried')['results']),1)
        with path.open('a',encoding='utf-8') as f:f.write(json.dumps(error)+'\n')
        ingest(self.config)
        self.assertEqual(len(search(self.db,'retried')['results']),1)


if __name__=='__main__':unittest.main()
