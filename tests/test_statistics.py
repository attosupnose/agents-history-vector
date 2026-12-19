import json
import tempfile
import unittest
from pathlib import Path

from scripts.agents_hub.db import connect
from scripts.agents_hub.ingest import ingest
from scripts.agents_hub.statistics import statistics


class StatisticsTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.logs=self.root/'logs';self.logs.mkdir();self.db=self.root/'db.sqlite'
        self.config=dict(database=str(self.db),sources=[str(self.logs)],chunk_chars=600,chunk_overlap=100,batch_lines=10,max_record_bytes=10000)

    def tearDown(self):self.tmp.cleanup()

    def write(self,id,records,internal=False):
        payload=dict(id=id,cwd='E:/Shared')
        if internal:payload['thread_source']='guardian_review'
        rows=[dict(type='session_meta',payload=payload)]+records
        (self.logs/(id+'.jsonl')).write_text('\n'.join(json.dumps(r) for r in rows)+'\n',encoding='utf-8')

    def text(self,text,role='user',phase=''):
        return dict(type='response_item',timestamp='2026-10-14T12:00:00Z',payload=dict(type='message',role=role,content=text,phase=phase))

    def test_type_totals_hidden_sessions_and_shared_project_are_counted_once(self):
        self.write('codex',[self.text('question'),self.text('ordinary','assistant'),self.text('final','assistant','final'),
            dict(type='response_item',payload=dict(type='reasoning',summary=[dict(type='summary_text',text='thought')])),
            dict(type='response_item',payload=dict(type='function_call',name='shell',arguments='hello',call_id='call')),
            dict(type='response_item',payload=dict(type='function_call_output',output='result',call_id='call')),
            dict(type='event_msg',payload=dict(type='task_complete')),
            self.text('<environment_context>context</environment_context>')])
        self.write('zcode',[self.text('another question')])
        self.write('review',[self.text('hidden question')],internal=True)
        ingest(self.config)
        con=connect(self.db)
        with con:con.execute("UPDATE sessions SET provider='zcode' WHERE id='codex:zcode'")
        con.close()
        result=statistics(self.db)
        totals=result['totals'];agents={a['agent']:a for a in result['agents']}
        self.assertEqual(totals['messages'],10)
        self.assertEqual(totals['sessions'],3)
        self.assertEqual(totals['files'],3)
        self.assertEqual(totals['projects'],1)
        self.assertEqual(totals['internal_messages'],1)
        self.assertEqual(totals['types'],dict(user=3,assistant=1,final=1,reasoning=1,tool_call=1,tool_output=1,turn_end=1,other=1))
        self.assertEqual(sum(totals['types'].values()),totals['messages'])
        self.assertEqual(agents['zcode']['messages'],1)
        self.assertEqual(agents['codex']['messages'],9)
        self.assertEqual(totals['semantic_eligible'],7)
        self.assertEqual(totals['semantic_indexed'],0)
        for agent in agents.values():self.assertEqual(sum(agent['types'].values()),agent['messages'])
        # Completed messages and partial units have independent progress counts;
        # obsolete hidden-session vectors are excluded from available coverage.
        con=connect(self.db)
        con.executescript('CREATE TABLE semantic_messages(message_id INTEGER PRIMARY KEY);CREATE TABLE semantic_units(id INTEGER PRIMARY KEY,message_id INTEGER);')
        ids=[r[0] for r in con.execute("SELECT id FROM messages WHERE role='user'")]
        with con:
            con.executemany('INSERT INTO semantic_messages VALUES(?)',[(i,) for i in ids])
            con.executemany('INSERT INTO semantic_units(message_id) VALUES(?)',[(i,) for i in ids for _ in range(2)])
        con.close()
        result=statistics(self.db)
        self.assertEqual(result['totals']['semantic_indexed'],2)
        self.assertEqual(result['totals']['semantic_units'],4)

    def test_empty_database_has_no_phantom_sources(self):
        ingest(self.config)
        result=statistics(self.db)
        self.assertEqual(result['agents'],[])
        self.assertEqual(result['totals']['messages'],0)
        self.assertEqual(result['totals']['types']['final'],0)


if __name__=='__main__':unittest.main()
