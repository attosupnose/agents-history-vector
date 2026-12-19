import json
import tempfile
import threading
import unittest
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from scripts.agents_hub.db import backup, connect
from scripts.agents_hub.ingest import index_lock, ingest
from scripts.agents_hub.redact import redact
from scripts.agents_hub.search import context, final_answer, read_message, search, session_page, status
from scripts.agents_hub.web import Handler


def meta(session="s1", project="E:/Project"):
    return {"type": "session_meta", "timestamp": "2026-10-13T10:00:00Z", "payload": {"id": session, "cwd": project}}


def message(text, role="user", timestamp="2026-10-13T10:01:00Z"):
    return {"type": "response_item", "timestamp": timestamp,
            "payload": {"type": "message", "role": role, "content": [{"type": "input_text", "text": text}]}}


class AppTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "logs"
        self.source.mkdir()
        self.db = self.root / "agent.db"
        self.config = dict(database=str(self.db), sources=[str(self.source)], chunk_chars=600,
                           chunk_overlap=100, batch_lines=2, max_record_bytes=1024*1024)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, records, file="a.jsonl", append=False, newline=True):
        path = self.source / file
        with path.open("ab" if append else "wb") as handle:
            text = "\n".join(json.dumps(r, ensure_ascii=False) for r in records)
            handle.write((text + ("\n" if newline else "")).encode("utf-8"))
        return path

    def test_repeat_import_preserves_repeated_events_and_sessions(self):
        self.write([meta(), message("одинаковая фраза"), message("одинаковая фраза")])
        self.write([meta("s2"), message("одинаковая фраза")], "b.jsonl")
        self.assertEqual(ingest(self.config)["messages_added"], 3)
        self.assertEqual(ingest(self.config)["messages_added"], 0)
        self.assertEqual(len(search(self.db,"одинаков")['results']), 3)

    def test_fast_pages_and_successful_source_update(self):
        self.write([meta()]+[message('page match '+str(i),timestamp=f'2026-10-13T10:{i:02}:00Z') for i in range(25)])
        ingest(self.config)
        first=search(self.db,'page',limit=10,sort='date_desc',count_total=False)
        second=search(self.db,'page',limit=10,offset=10,sort='date_desc',count_total=False)
        last=search(self.db,'page',limit=10,offset=20,sort='date_desc',count_total=False)
        self.assertEqual([len(p['results']) for p in (first,second,last)],[10,10,5])
        self.assertTrue(first['has_more']);self.assertFalse(first['total_exact'])
        self.assertFalse(last['has_more']);self.assertTrue(last['total_exact'])
        self.assertFalse({r['id'] for r in first['results']} & {r['id'] for r in second['results']})
        self.assertTrue(first['results'][0]['timestamp'].startswith('2026-10-13T10:24:00'))
        before=status(self.db)
        self.assertTrue(before['sources_updated_at'])
        con=connect(self.db)
        with con:con.execute("UPDATE ingest_sources SET status='error',updated_at='2099-01-01',error='offline'")
        con.close()
        after=status(self.db)
        self.assertEqual(before['sources_updated_at'],after['sources_updated_at'])

    def test_machine_and_author_filters(self):
        self.write([meta('local'),message('facet question'),message('facet answer',role='assistant')])
        remote=self.write([meta('remote'),message('facet question'),message('facet answer',role='assistant')],file='b.jsonl')
        ingest(self.config)
        con=connect(self.db)
        with con:con.execute("UPDATE files SET machine='remote' WHERE path=?",(str(remote.resolve()),))
        con.close()
        for mode in ('words','substring'):
            result=search(self.db,'facet',mode=mode,machines=['remote'],authors=['user'])['results']
            self.assertEqual(len(result),1)
            self.assertEqual((result[0]['machine'],result[0]['role']),('remote','user'))
            self.assertEqual(search(self.db,'facet',mode=mode,authors=[],machines=['remote'])['results'],[])
            self.assertEqual(search(self.db,'facet',mode=mode,machines=[])['results'],[])
        self.assertEqual(status(self.db)['machines'],['local','remote'])
        with self.assertRaises(ValueError):search(self.db,'facet',authors=['unknown'])

    def test_partial_line_is_consumed_only_after_newline(self):
        path = self.write([meta(), message("дописанное сообщение")], newline=False)
        self.assertEqual(ingest(self.config)["messages_added"], 0)
        with path.open("ab") as handle:
            handle.write(b"\n")
        self.assertEqual(ingest(self.config)["messages_added"], 1)

    def test_reset_removes_stale_text_and_indexes(self):
        self.write([meta(), message("старыйрезультат")])
        ingest(self.config)
        self.write([meta(), message("новыйрезультат")])
        self.assertEqual(ingest(self.config)["reset_files"], 1)
        self.assertEqual(search(self.db,"старыйрезультат")['results'], [])
        self.assertEqual(search(self.db,"старыйрезультат", mode="substring")['results'], [])
        self.assertEqual(len(search(self.db,"новыйрезультат")['results']), 1)

    def test_replaced_file_and_truncation(self):
        path = self.write([meta(), message("before"), message("another")])
        ingest(self.config)
        replacement = self.source / 'new.tmp'
        replacement.write_bytes((json.dumps(meta())+'\n'+json.dumps(message('after'))+'\n').encode())
        replacement.replace(path)
        self.assertEqual(ingest(self.config)["reset_files"], 1)
        self.assertEqual(status(self.db)['counts']['messages'], 1)
        path.write_bytes(b'')
        ingest(self.config)
        self.assertEqual(status(self.db)['counts']['messages'], 0)

    def test_batch_failure_keeps_checkpoint_and_retry_is_safe(self):
        self.write([meta(), message("atomic import")])
        with patch('scripts.agents_hub.ingest.chunk_text', side_effect=RuntimeError('simulated failure')):
            with self.assertRaises(RuntimeError):
                ingest(self.config)
        con = connect(self.db)
        try:
            self.assertEqual(con.execute('SELECT offset FROM files').fetchone()[0],0)
            self.assertEqual(con.execute('SELECT count(*) FROM messages').fetchone()[0],0)
        finally:
            con.close()
        self.assertEqual(ingest(self.config)['messages_added'],1)

    def test_long_tool_output_tail_context_and_pagination(self):
        tool = {"type":"response_item","timestamp":"2026-10-13T10:02:00Z",
                "payload":{"type":"custom_tool_call_output","call_id":"call1","output":"abc "*5000+'TAIL_FAILURE'}}
        self.write([meta(), message("начало"), tool, message("проверено", 'assistant')])
        ingest(self.config)
        rows = search(self.db,'TAIL_FAILURE')['results']
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['role'],'tool')
        full = read_message(self.db,rows[0]['id'],limit=50000)
        self.assertTrue(full['text'].endswith('TAIL_FAILURE'))
        self.assertEqual(len(context(self.db,rows[0]['id'])['messages']),3)
        page = session_page(self.db,rows[0]['session_id'],limit=2)
        self.assertTrue(page['has_more'])

    def test_filters_apply_before_limit(self):
        self.write([meta('other','E:/Other')]+[message('энергия решение') for _ in range(80)])
        self.write([meta('target','E:/Target'), message('энергия решение','assistant')], 'b.jsonl')
        ingest(self.config)
        for mode in ('words','substring'):
            rows=search(self.db,'энергия',mode=mode,project='E:/Target',role='assistant',since='2026-10-12',limit=1)['results']
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['project'],'E:/Target')
            self.assertEqual(search(self.db,'энергия',mode=mode,since='2026-10-14')['results'],[])

    def test_queries_are_literal_and_short_substrings_work(self):
        self.write([meta(),message('deploy-safe.ps1 A%_B SQL SELECT <script>alert(1)</script>')])
        ingest(self.config)
        self.assertEqual(len(search(self.db,'deploy-safe.ps1')['results']),1)
        self.assertEqual(len(search(self.db,'%_',mode='substring')['results']),1)
        self.assertEqual(len(search(self.db,'SELECT',mode='substring')['results']),1)
        self.assertEqual(search(self.db,'" OR 1=1 --')['results'],[])

    def test_event_mirrors_are_not_duplicated_and_tool_call_is_kept(self):
        call={'type':'response_item','payload':{'type':'function_call','name':'shell','arguments':'echo test','call_id':'c1'}}
        event={'type':'event_msg','payload':{'type':'user_message','message':'unique'}}
        self.write([meta(),message('unique'),event,call])
        ingest(self.config)
        self.assertEqual(status(self.db)['counts']['messages'],2)
        self.assertEqual(search(self.db,'echo')['results'][0]['kind'],'tool_call')

    def test_long_unicode_message_pages_use_codepoint_offsets(self):
        text='Русский 🛰️ текст 🐈 ' * 300
        self.write([meta(),message(text)])
        ingest(self.config)
        message_id=search(self.db,'Русский')['results'][0]['id']
        pieces=[]; start=0
        while True:
            page=read_message(self.db,message_id,start,limit=101)
            pieces.append(page['text'])
            if not page['has_more']: break
            start=page['next_start']
        self.assertEqual(''.join(pieces),text)

    def test_redaction_before_database_and_fts(self):
        secret='ghp_'+'a'*30
        self.write([meta(),message('password="verysecret" '+secret+' Bearer '+('b'*30))])
        ingest(self.config)
        con=connect(self.db)
        try:
            text=con.execute('SELECT text FROM messages').fetchone()[0]
            self.assertNotIn(secret,text)
            self.assertNotIn('verysecret',text)
        finally:
            con.close()
        self.assertEqual(search(self.db,'verysecret')['results'],[])
        self.assertEqual(search(self.db,secret,mode='substring')['results'],[])
        self.assertNotIn('abcDEF',redact('-----BEGIN PRIVATE KEY-----\nabcDEF\n-----END PRIVATE KEY-----'))

    def test_malformed_and_oversized_records_are_reported(self):
        self.config['max_record_bytes']=300
        self.write([meta()])
        with (self.source/'a.jsonl').open('ab') as handle:
            handle.write(b'{invalid}\n'+b'x'*500+b'\n')
        self.write([message('valid afterwards')],append=True)
        stats=ingest(self.config)
        self.assertEqual(stats['errors'],2)
        self.assertEqual(stats['messages_added'],1)
        self.assertEqual(status(self.db)['counts']['import_errors'],2)

    def test_exclusive_lock_and_backup(self):
        with index_lock(self.db):
            self.assertEqual(ingest(self.config)['status'],'already_running')
        self.write([meta(),message('backup')])
        ingest(self.config)
        target=self.root/'backup.db'
        backup(self.db,target)
        self.assertEqual(status(target)['counts']['messages'],1)

    def test_http_read_api_origin_restriction_and_static_ui(self):
        self.write([meta(),message('браузер')])
        ingest(self.config)
        server=ThreadingHTTPServer(('127.0.0.1',0),partial(Handler,database=str(self.db)))
        thread=threading.Thread(target=server.serve_forever)
        thread.start()
        base='http://127.0.0.1:'+str(server.server_port)
        try:
            with urlopen(base+'/api/status',timeout=5) as response:
                self.assertEqual(json.load(response)['counts']['messages'],1)
            with urlopen(base+'/api/statistics',timeout=5) as response:
                self.assertEqual(json.load(response)['totals']['messages'],1)
            with urlopen(base+'/',timeout=5) as response:
                self.assertIn('Найди нужный разговор.',response.read().decode())
                self.assertIn("script-src 'self'",response.headers['Content-Security-Policy'])
            with self.assertRaises(HTTPError) as failure:
                urlopen(Request(base+'/api/status',headers={'Origin':'https://evil.example'}),timeout=5)
            self.assertEqual(failure.exception.code,403)
            with self.assertRaises(HTTPError):
                urlopen(Request(base+'/api/status',headers={'Host':'evil.example'}),timeout=5)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_multiple_project_inclusion_exclusion_and_types(self):
        for i in range(3):
            self.write([meta(str(i),'E:/P'+str(i)),message('общая тема')],str(i)+'.jsonl')
        ingest(self.config)
        rows=search(self.db,'общая',projects=['E:/P0','E:/P1'],exclude_projects=['E:/P1'],categories=['user'])['results']
        self.assertEqual([r['project'] for r in rows],['E:/P0'])
        self.assertEqual(search(self.db,'общая',categories=[])['results'],[])
        self.assertEqual(len(search(self.db,'общая',exclude_projects=['E:/P1'])['results']),2)

    def test_date_sort_pagination_total_and_exclusive_upper_bound(self):
        self.write([meta(),message('sort marker',timestamp='2026-10-12T10:00:00Z'),
                    message('sort marker',timestamp='2026-10-13T10:00:00Z'),
                    message('sort marker',timestamp='2026-10-14T10:00:00Z')])
        ingest(self.config)
        descending=search(self.db,'sort',sort='date_desc',limit=1)
        self.assertEqual(descending['total'],3)
        self.assertEqual(descending['page_count'],3)
        self.assertTrue(descending['results'][0]['timestamp'].startswith('2026-10-14'))
        second=search(self.db,'sort',sort='date_desc',limit=1,offset=1)
        self.assertTrue(second['results'][0]['timestamp'].startswith('2026-10-13'))
        ascending=search(self.db,'sort',sort='date_asc',limit=1)
        self.assertTrue(ascending['results'][0]['timestamp'].startswith('2026-10-12'))
        bounded=search(self.db,'sort',since='2026-10-13',until='2026-10-14')
        self.assertEqual(bounded['total'],1)

    def test_thread_grouping_and_pinned_message_cover_all_pages(self):
        self.write([meta('one')]+[message('thread marker',timestamp=f'2026-10-13T10:{i:02d}:00Z') for i in range(4)])
        self.write([meta('two'),message('thread marker')],'b.jsonl')
        ingest(self.config)
        plain=search(self.db,'thread',sort='date_desc')
        self.assertEqual(plain['total'],5)
        grouped=search(self.db,'thread',sort='date_desc',group_threads=True,limit=1)
        self.assertEqual(grouped['total'],2)
        self.assertEqual(grouped['page_count'],2)
        second=search(self.db,'thread',sort='date_desc',group_threads=True,limit=1,offset=1)
        self.assertNotEqual(grouped['results'][0]['session_id'],second['results'][0]['session_id'])
        pin=next(r for r in plain['results'] if r['session_id']=='codex:one')
        for mode in ('words','substring'):
            reduced=search(self.db,'thread',mode=mode,collapsed_threads={'codex:one':pin['id']})
            self.assertEqual(reduced['total'],2)
            self.assertEqual([r['id'] for r in reduced['results'] if r['session_id']=='codex:one'],[pin['id']])
            self.assertTrue(all(r['agent']=='codex' for r in reduced['results']))

    def test_context_authors_and_types_are_intersected(self):
        self.write([meta(),message('question'),message('ordinary','assistant'),
                    {'type':'response_item','payload':{'type':'function_call','name':'shell','arguments':'echo test','call_id':'c1'}},
                    {'type':'response_item','payload':{'type':'reasoning','summary':[{'type':'summary_text','text':'thought'}]}},
                    message('answer','assistant'),{'type':'event_msg','payload':{'type':'task_complete'}}])
        ingest(self.config)
        selected=search(self.db,'question')['results'][0]['id']
        only_final=context(self.db,selected,authors=['user','agent'],types=['final'])['messages']
        self.assertEqual([r['text'] for r in only_final],['answer'])
        self.assertEqual(context(self.db,selected,authors=['user'],types=['final'])['messages'],[])
        self.assertEqual([r['text'] for r in context(self.db,selected,authors=['user'],types=[])['messages']],['question'])
        tools=context(self.db,selected,authors=['agent'],types=['tool'])['messages']
        self.assertEqual([r['kind'] for r in tools],['tool_call'])
        self.assertEqual(context(self.db,selected,authors=[],types=[])['messages'],[])
        all_types=context(self.db,selected,authors=['user','agent'],types=[])['messages']
        self.assertEqual(len(all_types),6)

    def test_reasoning_final_and_turn_end_independent_context_filters(self):
        start={'type':'turn_context','payload':{'turn_id':'turn1','cwd':'E:/Project'}}
        reasoning={'type':'response_item','payload':{'type':'reasoning','summary':[{'type':'summary_text','text':'открытое рассуждение'}],'encrypted_content':'never-readable'}}
        done={'type':'event_msg','timestamp':'2026-10-13T10:02:00Z','payload':{'type':'task_complete','turn_id':'turn1'}}
        self.write([meta(),start,message('вопрос'),reasoning,message('ответ','assistant'),done,
                    {'type':'turn_context','payload':{'turn_id':'turn2'}},message('новый вопрос')])
        ingest(self.config)
        reasoning_result=search(self.db,'рассуждение',categories=['reasoning'])['results']
        self.assertEqual(len(reasoning_result),1)
        self.assertEqual(search(self.db,'never-readable')['results'],[])
        user=search(self.db,'вопрос',categories=['user'],sort='date_asc')['results'][0]
        final=final_answer(self.db,user['id'])
        self.assertTrue(final['found'])
        self.assertTrue(final['same_turn'])
        self.assertEqual(read_message(self.db,final['message_id'])['channel'],'final')
        only_final=context(self.db,user['id'],categories=['final'])['messages']
        self.assertEqual(len(only_final),1)
        self.assertEqual(only_final[0]['id'],final['message_id'])
        only_end=context(self.db,user['id'],categories=['turn_end'])['messages']
        self.assertEqual([m['text'] for m in only_end],['Конец хода'])
        self.assertEqual(context(self.db,user['id'],categories=[])['messages'],[])
        newer=search(self.db,'новый вопрос',categories=['user'])['results'][0]
        self.assertFalse(final_answer(self.db,newer['id'])['found'])

    def test_session_lookup_paging_anchor_and_text_includes_final(self):
        self.write([meta('paging')]+[message(('line\n'*100 if i==3 else 'entry '+str(i)),role='assistant' if i%2 else 'user') for i in range(12)])
        ingest(self.config)
        first=session_page(self.db,'paging.jsonl',limit=3)
        self.assertEqual((first['total'],first['page_count'],first['page']),(12,4,0))
        last=session_page(self.db,'paging',page=-1,limit=3)
        self.assertEqual(last['page'],3);self.assertFalse(last['has_more'])
        anchor=last['messages'][1]['id']
        jumped=session_page(self.db,'codex:paging',anchor=anchor,viewport_height=900,viewport_width=650)
        self.assertIn(anchor,[m['id'] for m in jumped['messages']])
        pages=[session_page(self.db,'paging',page=p,viewport_height=900,viewport_width=650) for p in range(jumped['page_count'])]
        ids=[m['id'] for p in pages for m in p['messages']]
        self.assertEqual(len(ids),12);self.assertEqual(len(set(ids)),12)
        long_page=next(p for p in pages if any(m['text'].startswith('line\n') for m in p['messages']))
        self.assertEqual(len(long_page['messages']),1)
        self.assertEqual(long_page['messages'][0]['text'],'line\n'*100)
        self.assertFalse(long_page['messages'][0]['has_more'])
        normal=session_page(self.db,'paging',types=['text'])
        self.assertEqual(normal['total'],12)
        forced=session_page(self.db,'paging',authors=['user'],anchor=anchor)
        self.assertIn(anchor,[m['id'] for m in forced['messages']])
        with self.assertRaises(LookupError):session_page(self.db,'missing.jsonl')

    def test_subagents_hidden_and_session_scope_with_last_search_page(self):
        child=meta('child');child['payload'].update(source={'subagent':{'thread_spawn':{'parent_thread_id':'root'}}})
        self.write([meta('root')]+[message('scope marker '+str(i)) for i in range(4)])
        self.write([child,message('scope marker child')],'child.jsonl')
        self.write([meta('other'),message('scope marker other')],'other.jsonl')
        ingest(self.config)
        self.assertEqual(search(self.db,'scope')['total'],5)
        self.assertEqual(search(self.db,'scope',include_subagents=True)['total'],6)
        self.assertEqual(search(self.db,'scope',session_id='root.jsonl')['total'],4)
        self.assertEqual(search(self.db,'scope',session_id='root',include_subagents=True)['total'],5)
        tail=search(self.db,'scope',session_id='root',limit=3,count_total=False,last_page=True)
        self.assertEqual((tail['offset'],len(tail['results'])),(3,1))
        self.assertFalse(tail['has_more'])
        self.assertEqual(search(self.db,'',session_id='root')['total'],4)
        self.assertEqual(session_page(self.db,'root',include_subagents=True)['total'],5)

    def test_import_progress_reports_local_sources_separately(self):
        self.write([meta('first'),message('local first'),message('local second')])
        other=self.root/'other';other.mkdir()
        (other/'b.jsonl').write_text('\n'.join(json.dumps(r) for r in [meta('other'),message('other message')])+'\n',encoding='utf-8')
        self.config['agents']={'codex':{'sources':[dict(id='primary',paths=[str(self.source)]),dict(id='archive',machine='archive',paths=[str(other)])]}}
        events=[];result=ingest(self.config,progress=events.append)
        counts={row['source']:row['messages_added'] for row in result['source_results']}
        self.assertEqual(counts,{'primary':2,'archive':1})
        self.assertTrue(all(r['new_files']==1 and r['changed_files']==0 for r in result['source_results']))
        self.assertEqual({e['source'] for e in events if e.get('status')=='imported'},{'primary','archive'})
        self.assertTrue(any(e.get('source')=='primary' and e.get('status')=='checking_local' for e in events))
        second=ingest(self.config)
        self.assertTrue(all(r['messages_added']==0 and r['unchanged_files']==1 for r in second['source_results']))
        self.assertTrue(all(r['new_files']==0 and r['changed_files']==0 for r in second['source_results']))
        self.write([message('appended')],append=True)
        third={r['source']:r for r in ingest(self.config)['source_results']}
        self.assertEqual((third['primary']['new_files'],third['primary']['changed_files'],third['primary']['messages_added']),(0,1,1))
        self.assertEqual(third['archive']['changed_files'],0)

    def test_session_exclusion_covers_descendants_and_blank_browse(self):
        child=meta('child');child['payload']['parent_thread_id']='root'
        for name,header in [('root',meta('root')),('child',child),('other',meta('other'))]:
            self.write([header,message('exclude marker')],name+'.jsonl')
        ingest(self.config)
        for mode in ('words','substring'):
            result=search(self.db,'exclude',mode=mode,include_subagents=True,exclude_sessions=['codex:root'])
            self.assertEqual([r['session_id'] for r in result['results']],['codex:other'])
        self.assertEqual(search(self.db,'',session_id='root',exclude_sessions=['codex:root'])['results'],[])
        self.assertEqual(session_page(self.db,'root')['total'],1)
        with self.assertRaises(ValueError):search(self.db,'exclude',exclude_sessions=['x']*201)

    def test_empty_search_returns_latest_user_request_per_session_and_pages(self):
        self.write([meta('one'),message('old request',timestamp='2026-10-13T10:00:00Z'),
                    message('latest request',timestamp='2026-10-13T10:02:00Z'),
                    message('newer answer','assistant',timestamp='2026-10-13T10:09:00Z')])
        self.write([meta('two'),message('second session',timestamp='2026-10-13T10:01:00Z')],'b.jsonl')
        self.write([meta('no-user'),message('agent only','assistant',timestamp='2026-10-13T10:10:00Z')],'c.jsonl')
        ingest(self.config)
        for mode in ('words','substring','semantic','hybrid'):
            first=search(self.db,'   ',mode=mode,limit=1)
            second=search(self.db,'',mode=mode,limit=1,offset=1,count_total=False)
            self.assertTrue(first['recent_requests'])
            self.assertEqual(first['total'],2)
            self.assertTrue(second['total_exact'])
            self.assertEqual(second['page_count'],2)
            self.assertEqual(first['results'][0]['snippet'],'latest request')
            self.assertEqual(second['results'][0]['snippet'],'second session')
            self.assertTrue(first['has_more']);self.assertFalse(second['has_more'])
            self.assertNotEqual(first['results'][0]['session_id'],second['results'][0]['session_id'])
        last=search(self.db,'',limit=1,last_page=True)
        self.assertEqual(last['offset'],1)
        self.assertEqual(last['results'][0]['session_id'],'codex:two')
        # Explicit session browsing still includes its messages of both authors.
        scoped=search(self.db,'',session_id='one')
        self.assertEqual(scoped['total'],3)

    def test_empty_search_filters_before_selecting_session_representative(self):
        self.write([meta('one','E:/One'),message('early',timestamp='2026-10-13T10:01:00Z'),
                    message('late',timestamp='2026-10-13T10:03:00Z')])
        child=meta('child','E:/Two');child['payload']['parent_thread_id']='one'
        self.write([child,message('child request',timestamp='2026-10-13T10:04:00Z')],'child.jsonl')
        self.write([meta('two','E:/Two'),message('other',timestamp='2026-10-13T10:02:00Z')],'b.jsonl')
        ingest(self.config)
        self.assertEqual([r['snippet'] for r in search(self.db,'',until='2026-10-13T10:02:00Z')['results']],['early'])
        self.assertEqual([r['session_id'] for r in search(self.db,'',projects=['E:/Two'])['results']],['codex:two'])
        self.assertEqual(search(self.db,'',authors=['agent'])['results'],[])
        self.assertEqual(search(self.db,'',categories=['assistant'])['results'],[])
        self.assertEqual(search(self.db,'',engines=[])['results'],[])
        self.assertEqual(search(self.db,'',machines=['missing'])['results'],[])
        remaining=search(self.db,'',include_subagents=True,exclude_sessions=['codex:one'])
        self.assertEqual([r['session_id'] for r in remaining['results']],['codex:two'])

    def test_large_empty_search_without_http_control_is_not_interrupted(self):
        for n in range(30):
            self.write([meta('s'+str(n))]+[message('question '+str(i)) for i in range(20)],str(n)+'.jsonl')
        ingest(self.config)
        result=search(self.db,'',limit=5)
        self.assertEqual(result['total'],30)
        self.assertEqual(len({r['session_id'] for r in result['results']}),5)
        lazy=search(self.db,'',limit=2,count_total=False)
        self.assertEqual((lazy['total'],lazy['page_count'],lazy['total_exact']),(30,15,True))
        last=search(self.db,'',limit=2,count_total=False,last_page=True)
        self.assertEqual(last['offset'],28)
        self.assertFalse(last['has_more'])

    def test_single_long_session_message_is_complete_beyond_message_api_limit(self):
        text='Длинное сообщение\n'*5000
        self.write([meta('long-full'),message(text)]);ingest(self.config)
        page=session_page(self.db,'long-full',viewport_height=900,viewport_width=650)
        self.assertEqual(len(page['messages']),1)
        self.assertEqual(page['messages'][0]['text'],text)
        self.assertFalse(page['messages'][0]['has_more'])

    def test_favorites_http_persist_and_require_local_json_post(self):
        from scripts.agents_hub.favorites import favorites
        from scripts.agents_hub.db import initialize
        self.write([meta('favorite'),message('favorite marker')]);ingest(self.config)
        server=ThreadingHTTPServer(('127.0.0.1',0),partial(Handler,database=str(self.db)))
        thread=threading.Thread(target=server.serve_forever);thread.start()
        base='http://127.0.0.1:'+str(server.server_port)
        def post(payload,**headers):
            return urlopen(Request(base+'/api/favorites',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json',**headers}),timeout=5)
        try:
            for _ in range(2):
                with post(dict(session_id='favorite.jsonl',favorite=True)) as r:self.assertTrue(json.load(r)['favorite'])
            initialize(self.db)
            self.assertEqual([r['session_id'] for r in favorites(self.db)['sessions']],['codex:favorite'])
            with post(dict(session_id='favorite',title='Моя сессия')) as r:self.assertEqual(json.load(r)['title'],'Моя сессия')
            with post(dict(session_id='favorite',favorite=True)) as r:self.assertEqual(json.load(r)['title'],'Моя сессия')
            self.assertEqual(favorites(self.db)['sessions'][0]['title'],'Моя сессия')
            info=session_page(self.db,'favorite')['session']
            self.assertEqual((info['launch_project'],info['title']),('E:/Project','Моя сессия'))
            with self.assertRaises(HTTPError) as err:post(dict(session_id='favorite',title='x'*161))
            self.assertEqual(err.exception.code,400)
            with post(dict(session_id='favorite',title='')) as r:self.assertEqual(json.load(r)['title'],'')
            with urlopen(base+'/api/favorites') as r:self.assertEqual(len(json.load(r)['sessions']),1)
            with urlopen(base+'/api/version') as r:self.assertIn('version',json.load(r))
            with urlopen(base+'/api/help') as r:self.assertIn('exclude_sessions',json.load(r)['search_parameters'])
            with urlopen(base+'/api/search?q=favorite&exclude_sessions=%5B%22codex%3Afavorite%22%5D') as r:self.assertEqual(json.load(r)['results'],[])
            with self.assertRaises(HTTPError) as err:post(dict(session_id='favorite',favorite=False),Origin='https://evil.example')
            self.assertEqual(err.exception.code,403)
            with self.assertRaises(HTTPError) as err:post(dict(session_id='favorite',favorite='yes'))
            self.assertEqual(err.exception.code,400)
            with post(dict(session_id='favorite',favorite=False)) as r:self.assertFalse(json.load(r)['favorite'])
            self.assertEqual(favorites(self.db)['sessions'],[])
        finally:server.shutdown();server.server_close();thread.join(timeout=5)

    def test_v1_migration_backfills_without_duplicate_text(self):
        self.write([meta(),{'type':'turn_context','payload':{'turn_id':'old-turn'}},message('прежнее сообщение'),
                    {'type':'response_item','payload':{'type':'reasoning','summary':[{'type':'summary_text','text':'мысль'}]}}])
        ingest(self.config)
        con=connect(self.db)
        try:
            with con:
                con.execute("DELETE FROM messages WHERE kind='reasoning'")
                con.execute('ALTER TABLE messages DROP COLUMN turn_id')
                con.execute('ALTER TABLE files DROP COLUMN parser_version')
                con.execute('ALTER TABLE files DROP COLUMN turn_id')
                con.execute('PRAGMA user_version=1')
        finally:
            con.close()
        result=ingest(self.config)
        self.assertEqual(result['messages_added'],1)
        self.assertEqual(status(self.db)['counts']['messages'],2)
        self.assertEqual(search(self.db,'прежнее')['results'][0]['turn_id'],'old-turn')

    def test_technical_reviews_are_optional_and_bootstrap_is_not_user_text(self):
        internal=meta('review');internal['payload']['thread_source']='guardian_review'
        self.write([internal,message('технический запрос')],'review.jsonl')
        self.write([meta(),message('<environment_context>technical</environment_context>'),message('настоящий запрос')])
        ingest(self.config)
        self.assertEqual(search(self.db,'технический')['results'],[])
        self.assertEqual(len(search(self.db,'технический',include_internal=True)['results']),1)
        self.assertEqual(search(self.db,'technical',categories=['user'])['results'],[])

    def test_legacy_bootstrap_role_is_repaired_without_reindex(self):
        self.write([meta(),message('<environment_context>legacy bootstrap</environment_context>')])
        ingest(self.config)
        con=connect(self.db)
        try:
            with con:
                con.execute("UPDATE messages SET role='user',kind='text'")
        finally:
            con.close()
        self.assertEqual(ingest(self.config)['messages_added'],0)
        self.assertEqual(search(self.db,'legacy',categories=['user'])['results'],[])


if __name__ == '__main__':
    unittest.main()
