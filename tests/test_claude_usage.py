import json,tempfile,unittest
from pathlib import Path

from scripts.agents_hub.db import connect
from scripts.agents_hub.ingest import ingest
from scripts.agents_hub.search import context,search,read_message
from scripts.agents_hub.statistics import statistics
from scripts.agents_hub.usage import codex_delta,normalize


class ClaudeUsageTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.logs=self.root/'logs';self.logs.mkdir();self.db=self.root/'db.sqlite'
        self.config=dict(database=str(self.db),sources=[],agents={'claude':{'sources':[dict(id='claude-local',type='local',paths=[str(self.logs)])]}},chunk_chars=600,chunk_overlap=100,batch_lines=2,max_record_bytes=100000)

    def tearDown(self):self.tmp.cleanup()

    def entry(self,type,uuid,content,api='',block=0,stop=None,usage=None,meta=False):
        return dict(type=type,uuid=uuid,sessionId='same-session',cwd='E:/Project',timestamp='2026-10-14T12:00:00Z',isMeta=meta,apiBlockIndex=block,
                    message=dict(role=type,content=content,id=api,model='claude-test',stop_reason=stop,usage=usage))

    def write(self,rows,name='a.jsonl',append=False):
        with (self.logs/name).open('a' if append else 'w',encoding='utf-8') as f:
            for row in rows:f.write(json.dumps(row)+'\n')

    def test_blocks_tools_final_and_usage_deduplicate_across_copies(self):
        usage=dict(input_tokens=100,cache_read_input_tokens=50,cache_creation_input_tokens=20,cache_creation=dict(ephemeral_5m_input_tokens=5,ephemeral_1h_input_tokens=15),output_tokens=40,output_tokens_details=dict(thinking_tokens=10))
        rows=[self.entry('user','u','question'),self.entry('assistant','a1',[dict(type='thinking',thinking='thought',signature='secret signature')],'call1',0,usage=usage),
              self.entry('assistant','a2',[dict(type='text',text='final answer')],'call1',1,'end_turn',usage),
              self.entry('assistant','a3',[dict(type='tool_use',id='tool1',name='shell',input={'command':'test'})],'call2',0,'tool_use',usage),
              self.entry('user','t',[dict(type='tool_result',tool_use_id='tool1',content='result')]),self.entry('user','meta','technical injection',meta=True)]
        self.write(rows);ingest(self.config)
        first=statistics(self.db)
        self.assertEqual(first['usage']['totals']['records'],2)
        self.assertEqual(first['usage']['totals']['input_total'],340)
        self.assertEqual(first['usage']['totals']['input_uncached'],200)
        self.assertEqual(first['usage']['totals']['cache_write'],40)
        self.assertEqual(first['usage']['totals']['output'],80)
        self.assertEqual(first['usage']['totals']['reasoning'],20)
        selected=search(self.db,'question')['results'][0]
        self.assertEqual(selected['agent'],'claude')
        finals=context(self.db,selected['id'],authors=['user','agent'],types=['final'])['messages']
        self.assertEqual([r['text'] for r in finals],['final answer'])
        self.assertEqual(search(self.db,'technical',categories=['user'])['results'],[])
        self.assertEqual(search(self.db,'signature')['results'],[])
        self.assertEqual(search(self.db,'result',categories=['tool'])['results'][0]['role'],'tool')
        self.write(rows,'copy.jsonl');ingest(self.config)
        second=statistics(self.db)
        self.assertEqual(second['totals']['messages'],first['totals']['messages'])
        self.assertEqual(second['usage']['totals']['records'],2)

    def test_sidechain_is_hidden_without_losing_its_messages(self):
        self.write([self.entry('user','root','shared marker root')])
        child=self.entry('assistant','child','shared marker child');child.update(isSidechain=True,agentId='worker')
        self.write([child],'agent-worker.jsonl');ingest(self.config)
        self.assertEqual(len(search(self.db,'shared')['results']),1)
        both=search(self.db,'shared',include_subagents=True)['results']
        self.assertEqual(len(both),2)
        con=connect(self.db)
        try:
            row=con.execute("SELECT is_subagent,parent_session_id FROM sessions WHERE id='claude:same-session:agent:worker'").fetchone()
            self.assertEqual(tuple(row),(1,'claude:same-session'))
        finally:con.close()

    def test_launch_folder_and_favorite_title_survive_cwd_changes_and_v8_migration(self):
        from scripts.agents_hub.favorites import set_favorite,favorites
        from scripts.agents_hub.db import initialize
        first=self.entry('user','first','launch marker');first['cwd']='D:/repo'
        last=self.entry('assistant','last','later marker');last['cwd']='D:/repo/sample-app'
        self.write([first,last]);ingest(self.config)
        set_favorite(self.db,'claude:same-session',True)
        con=connect(self.db)
        try:
            with con:
                con.execute('ALTER TABLE sessions DROP COLUMN launch_project')
                con.execute('ALTER TABLE session_favorites DROP COLUMN title')
                con.execute("DELETE FROM maintenance_state WHERE key='launch_projects_v1'")
                con.execute('PRAGMA user_version=8')
        finally:con.close()
        initialize(self.db)
        row=favorites(self.db)['sessions'][0]
        self.assertEqual((row['launch_project'],row['project'],row['title']),('D:/repo','D:/repo/sample-app',''))
        set_favorite(self.db,'claude:same-session',title='Перенос сервисов')
        newer=self.entry('user','newer','newer marker');newer['cwd']='D:/repo/other'
        self.write([newer],append=True);ingest(self.config)
        row=favorites(self.db)['sessions'][0]
        self.assertEqual((row['launch_project'],row['project'],row['title']),('D:/repo','D:/repo/other','Перенос сервисов'))
        with self.assertRaises(ValueError):set_favorite(self.db,'claude:same-session',title='bad\nname')
        set_favorite(self.db,'claude:same-session',title='')
        self.assertEqual(favorites(self.db)['sessions'][0]['title'],'')

    def test_recorded_cost_state_is_latest_snapshot_not_added_per_record(self):
        self.write([self.entry('user','u','question'),dict(type='cost-state',sessionId='same-session',totalCostUSD=1.5,totalAPIDuration=100,hasUnknownModelCost=True)])
        ingest(self.config)
        self.write([dict(type='cost-state',sessionId='same-session',totalCostUSD=2.5,totalAPIDuration=150,hasUnknownModelCost=True)],append=True);ingest(self.config)
        info=statistics(self.db)['usage']['reported_state_totals']
        self.assertEqual(info['reported_cost_usd'],2.5)
        self.assertEqual(info['api_duration_ms'],150)
        self.assertEqual(info['unknown_model_sessions'],1)

    def test_shared_namespace_copies_keep_original_machine_and_final(self):
        row=self.entry('assistant','reply',[dict(type='text',text='final answer')],'api',stop='end_turn',usage=dict(input_tokens=10,output_tokens=20))
        self.write([self.entry('user','user','question'),row]);ingest(self.config)
        other=self.root/'buffer';other.mkdir()
        copy=dict(row,message=dict(row['message'],stop_reason=None))
        (other/'copy.jsonl').write_text(json.dumps(copy)+'\n')
        self.config['agents']['claude']['sources'].append(dict(id='archive',machine='archive',namespace='',paths=[str(other)]))
        ingest(self.config)
        result=search(self.db,'final answer')['results']
        self.assertEqual(len(result),1);self.assertEqual(result[0]['machine'],'local')
        self.assertEqual(read_message(self.db,result[0]['id'])['channel'],'final')
        con=connect(self.db)
        try:usage=con.execute('SELECT machine,input_total FROM usage_calls').fetchone()
        finally:con.close()
        self.assertEqual(tuple(usage),('local',10))

    def test_exact_snapshot_alias_is_rechecked_after_original_replacement(self):
        rows=[self.entry('user','u','original question')]
        self.write(rows);ingest(self.config);self.write(rows,'copy.jsonl')
        report=ingest(self.config);self.assertEqual(report['claude_duplicate_files'],1)
        self.write([self.entry('user','new','replacement question')]);ingest(self.config)
        self.assertEqual(len(search(self.db,'original question')['results']),1)
        self.assertEqual(len(search(self.db,'replacement question')['results']),1)

    def test_extended_snapshot_reuses_verified_prefix_and_invalidates_alias_chain(self):
        first=[self.entry('user','u','original question')]
        longer=first+[self.entry('assistant','a',[dict(type='text',text='answer')],'api',stop='end_turn',usage=dict(input_tokens=10,output_tokens=20))]
        self.write(first);ingest(self.config);size=(self.logs/'a.jsonl').stat().st_size
        self.write(longer,'extended.jsonl');report=ingest(self.config)
        self.assertEqual(report['claude_reused_bytes'],size)
        self.write(longer,'extended-copy.jsonl');ingest(self.config)
        self.write([self.entry('user','new','replacement question')]);ingest(self.config)
        self.assertEqual(len(search(self.db,'original question')['results']),1)
        self.assertEqual(len(search(self.db,'answer')['results']),1)
        self.assertEqual(statistics(self.db)['usage']['totals']['input_total'],10)

    def test_older_partial_response_does_not_replace_final_text_or_usage(self):
        final=self.entry('assistant','a',[dict(type='text',text='complete final answer')],'api',stop='end_turn',usage=dict(input_tokens=100,cache_read_input_tokens=50,output_tokens=40))
        self.write([final]);ingest(self.config)
        older=dict(final,timestamp='2026-10-14T11:59:00Z',message=dict(final['message'],content=[dict(type='text',text='complete')],usage={},stop_reason=None))
        self.write([older],'older.jsonl');ingest(self.config)
        self.assertEqual(search(self.db,'final answer')['total'],1)
        self.assertEqual(statistics(self.db)['usage']['totals']['input_total'],150)

    def test_final_response_id_is_literal_and_does_not_match_sql_wildcards(self):
        self.write([self.entry('user','u','question'),self.entry('assistant','other',[dict(type='text',text='unfinished answer')],'callX1'),
                    self.entry('assistant','done',[dict(type='text',text='finished answer')],'call_1',stop='end_turn')])
        ingest(self.config)
        unfinished=search(self.db,'unfinished')['results'][0]
        self.assertEqual(read_message(self.db,unfinished['id'])['channel'],'')
        finished=search(self.db,'finished')['results'][0]
        self.assertEqual(read_message(self.db,finished['id'])['channel'],'final')

    def test_fork_shared_history_search_once_and_branch_context_remains(self):
        user=self.entry('user','shared-user','shared question')
        answer=self.entry('assistant','shared-reply',[dict(type='text',text='shared answer')],'shared-api',stop='end_turn',usage=dict(input_tokens=10,output_tokens=20))
        fork=[dict(r,sessionId='fork-two',cwd='E:/Fork') for r in (user,answer)]
        fork.extend([dict(self.entry('user','next','next question'),sessionId='fork-two',cwd='E:/Fork'),
                     dict(self.entry('assistant','own',[dict(type='text',text='fork own reply')],'new-api',stop='end_turn',usage=dict(input_tokens=30,output_tokens=40)),sessionId='fork-two',cwd='E:/Fork')])
        self.write([user,answer]);self.write(fork,'fork.jsonl');ingest(self.config)
        self.assertEqual(search(self.db,'shared answer')['total'],1)
        self.assertEqual(search(self.db,'shared answer',mode='substring')['total'],1)
        self.assertEqual(search(self.db,'shared answer',group_threads=True)['total'],1)
        selected=search(self.db,'shared answer',projects=['E:/Fork'])['results'][0]
        self.assertEqual(selected['session_id'],'claude:fork-two')
        own=search(self.db,'fork own reply')['results'][0]
        self.assertIn('shared answer',[r['text'] for r in context(self.db,own['id'],radius=30)['messages']])
        info=statistics(self.db)
        self.assertGreater(info['totals']['shared_history_copies'],0)
        self.assertEqual(info['usage']['totals']['input_total'],40)

    def test_repeated_text_with_distinct_native_ids_is_not_a_duplicate(self):
        a=self.entry('assistant','one',[dict(type='text',text='same answer')],'api-one',stop='end_turn')
        b=dict(self.entry('assistant','two',[dict(type='text',text='same answer')],'api-two',stop='end_turn'),sessionId='another-session')
        self.write([a,b]);ingest(self.config)
        self.assertEqual(search(self.db,'same answer')['total'],2)

    def test_fork_edits_invalidate_shared_identity_without_losing_other_copy(self):
        a=self.entry('assistant','one',[dict(type='text',text='shared answer')],'api',stop='end_turn')
        b=dict(a,sessionId='another-session');self.write([a,b]);ingest(self.config)
        self.assertEqual(search(self.db,'shared answer')['total'],1)
        changed=dict(b,timestamp='2026-10-14T12:01:00Z',message=dict(b['message'],content=[dict(type='text',text='changed answer')]))
        self.write([changed],append=True);ingest(self.config)
        self.assertEqual(search(self.db,'shared answer')['total'],1)
        self.assertEqual(search(self.db,'changed answer')['total'],1)

    def test_independent_machine_namespaces_keep_same_session_ids_separate(self):
        other=self.root/'other';other.mkdir()
        row=self.entry('user','same-uuid','question')
        self.write([row]);(other/'a.jsonl').write_text(json.dumps(row)+'\n')
        self.config['agents']['claude']['sources'].append(dict(id='other-claude',type='local',machine='another-pc',paths=[str(other)]))
        ingest(self.config);rows=search(self.db,'question')['results']
        self.assertEqual(len(rows),2)
        self.assertEqual({r['machine'] for r in rows},{'local','another-pc'})
        self.assertEqual(len({r['session_id'] for r in rows}),2)

    def test_normalization_does_not_add_cache_or_reasoning_twice(self):
        codex=normalize('codex',dict(input_tokens=100,cached_input_tokens=70,output_tokens=40,reasoning_output_tokens=30))
        self.assertEqual(codex['input_total'],100);self.assertEqual(codex['input_uncached'],30);self.assertEqual(codex['output'],40)
        zcode=normalize('zcode',dict(input_tokens=100,cache_read_input_tokens=70,cache_creation_input_tokens=5))
        self.assertEqual(zcode['input_total'],100);self.assertEqual(zcode['input_uncached'],25)
        inherited,state=codex_delta(dict(total_token_usage=dict(input_tokens=1000,cached_input_tokens=800,output_tokens=200),last_token_usage=dict(input_tokens=100,cached_input_tokens=80,output_tokens=20)),{})
        self.assertEqual(inherited['input_total'],100)
        repeated,_=codex_delta(dict(total_token_usage=dict(input_tokens=1000,cached_input_tokens=800,output_tokens=200)),state)
        self.assertEqual(repeated['input_total'],0)
        reset,_=codex_delta(dict(total_token_usage=dict(input_tokens=50,cached_input_tokens=20,output_tokens=10)),state)
        self.assertEqual(reset['input_total'],50)

    def test_codex_usage_incremental_counter_resume_and_copy_deduplication(self):
        self.config['agents']={'codex':{'sources':[dict(id='local-codex',type='local',paths=[str(self.logs)])]}}
        meta=dict(type='session_meta',payload=dict(id='codex-id',cwd='E:/Project'))
        event=dict(type='event_msg',timestamp='2026-10-14T12:00:00Z',payload=dict(type='token_count',info=dict(total_token_usage=dict(input_tokens=1000,cached_input_tokens=800,output_tokens=200),last_token_usage=dict(input_tokens=100,cached_input_tokens=80,output_tokens=20))))
        self.write([meta,event,event]);ingest(self.config)
        self.assertEqual(statistics(self.db)['usage']['totals']['input_total'],100)
        self.write([meta,event,event],'copy.jsonl');ingest(self.config)
        self.assertEqual(statistics(self.db)['usage']['totals']['records'],1)
        event2=dict(event,timestamp='2026-10-14T12:01:00Z',payload=dict(type='token_count',info=dict(total_token_usage=dict(input_tokens=1100,cached_input_tokens=850,output_tokens=230))))
        self.write([event2],append=True);ingest(self.config)
        self.assertEqual(statistics(self.db)['usage']['totals']['input_total'],200)


if __name__=='__main__':unittest.main()
