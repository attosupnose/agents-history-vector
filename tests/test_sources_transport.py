import io,json,os,shlex,sqlite3,subprocess,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import Mock,patch

from scripts.agents_hub.sources import normalize_sources,prepare_sources
from scripts.agents_hub.transport import sync_source,RemoteReader,SSHUnavailableError
from scripts.agents_hub.db import initialize,connect


class SourcesTransportTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.remote=self.root/'remote';self.remote.mkdir();self.data=self.root/'data';self.data.mkdir()
        self.spec=dict(id='test-ssh',type='ssh',agent='codex',machine='test-pc',namespace='test-pc',host='test-alias',python=sys.executable,shell='posix',paths=[str(self.remote)],enabled=True,timeout_seconds=5)
        self.processes=[];real_popen=subprocess.Popen
        def local_wire(args,**kwargs):
            # Exercise the real wire program, gzip frames and filesystem reads;
            # replace only the SSH hop, whose host/auth are not test fixtures.
            if self.spec['shell']=='cmd':command='cmd.exe /d /s /c '+args[-1]
            elif self.spec['shell']=='powershell':command=['powershell.exe','-NoProfile','-NonInteractive','-Command',args[-1]]
            else:command=shlex.split(args[-1])
            child=real_popen(command,**kwargs);self.processes.append(child);return child
        self.popen=patch('scripts.agents_hub.transport.subprocess.Popen',side_effect=local_wire);self.popen.start()

    def tearDown(self):
        self.popen.stop()
        for process in self.processes:self.assertIsNotNone(process.poll())
        self.tmp.cleanup()

    def test_incremental_append_replacement_and_provenance(self):
        source=self.remote/'a.jsonl';source.write_bytes(b'{"old":1}\n')
        first=sync_source(self.spec,self.data)
        target=Path(first['paths'][0]);self.assertEqual(target.read_bytes(),source.read_bytes())
        self.assertTrue(first['origin_map'][str(target)].startswith('ssh://test-alias/'))
        with source.open('ab') as f:f.write(b'{"new":2}\n')
        second=sync_source(self.spec,self.data);self.assertEqual(Path(second['paths'][0]).read_bytes(),source.read_bytes())
        source.write_bytes(b'{"replacement":3}\n')
        third=sync_source(self.spec,self.data);self.assertEqual(Path(third['paths'][0]).read_bytes(),source.read_bytes())
        self.assertTrue(all(p.returncode==0 for p in self.processes))

    def test_sqlite_snapshot_includes_uncheckpointed_wal_and_keeps_source_bytes(self):
        source=self.remote/'zcode.sqlite';con=sqlite3.connect(source)
        con.execute('PRAGMA journal_mode=WAL');con.execute('CREATE TABLE sample(value TEXT)');con.execute("INSERT INTO sample VALUES('in wal')");con.commit()
        before=source.read_bytes();self.spec.update(agent='zcode',database=str(source),paths=[])
        local=sync_source(self.spec,self.data)
        snap=sqlite3.connect(local['database']);self.assertEqual(snap.execute('SELECT value FROM sample').fetchone()[0],'in wal');snap.close()
        self.assertEqual(source.read_bytes(),before);con.close()

    def test_deadline_returns_cached_files_without_spawning_new_connection(self):
        (self.remote/'a.jsonl').write_bytes(b'{}\n')
        sync_source(self.spec,self.data);before=len(self.processes)
        result=sync_source(self.spec,self.data,deadline=time.monotonic()-1)
        self.assertEqual(result['sync_status'],'paused');self.assertEqual(len(result['paths']),1)
        self.assertEqual(len(self.processes),before)

    def test_partial_large_file_resumes_even_when_remote_version_is_unchanged(self):
        source=self.remote/'large.jsonl';source.write_bytes(b'{"first":1}\n{"second":2}\n')
        def pause_after_chunk(value):raise TimeoutError('test budget')
        with patch('scripts.agents_hub.transport.TRANSFER_BYTES',12):
            first=sync_source(self.spec,self.data,progress=pause_after_chunk)
            target=Path(first['paths'][0]);self.assertEqual(first['sync_status'],'paused')
            self.assertEqual(target.read_bytes(),source.read_bytes()[:12]);identity=target.stat().st_ino
            second=sync_source(self.spec,self.data)
        self.assertEqual(Path(second['paths'][0]).read_bytes(),source.read_bytes())
        self.assertEqual(target.stat().st_ino,identity);self.assertEqual(second['sync_status'],'ok')

    def test_config_many_roots_and_disabled_ssh(self):
        config=dict(agents={'codex':{'sources':[dict(id='local',paths=['a','b']),dict(id='remote',type='ssh',machine='laptop',host='laptop',paths=['~/.codex/sessions'],enabled=False)]}})
        specs=normalize_sources(config,self.root)
        self.assertEqual(len(specs),2);self.assertTrue(Path(specs[0]['paths'][0]).is_absolute())
        self.assertEqual(specs[1]['paths'][0],'~/.codex/sessions');self.assertEqual(specs[1]['namespace'],'laptop')
        config['agents']['codex']['sources'][1]['host']='-oProxyCommand=bad'
        with self.assertRaises(ValueError):normalize_sources(config,self.root)

    def prepare_fixture(self):
        db=self.root/'sources.db';initialize(db)
        local=dict(id='local',agent='codex',type='local',machine='local',paths=[str(self.remote)],enabled=True)
        one=dict(self.spec,id='remote-codex',virtualbox_vm='test-vm')
        two=dict(self.spec,id='remote-claude',agent='claude',virtualbox_vm='test-vm')
        return connect(db),dict(database=str(db),source_specs=[local,one,two])

    def test_paused_vm_is_checked_once_and_never_connects_ssh(self):
        con,config=self.prepare_fixture();stats={};events=[]
        try:
            with patch('scripts.agents_hub.availability.virtualbox_state',return_value='paused') as check,patch('scripts.agents_hub.transport.sync_source') as sync:
                sources=prepare_sources(con,config,stats,progress=events.append)
            check.assert_called_once();sync.assert_not_called()
            self.assertEqual([s['id'] for s in sources],['local']);self.assertEqual(stats['source_skips'],2)
            self.assertEqual(stats.get('source_errors',0),0)
            self.assertEqual(len([e for e in events if e.get('status')=='vm_checked']),1)
            self.assertEqual({r[0] for r in con.execute("SELECT status FROM ingest_sources WHERE transport='ssh'")},{'skipped'})
        finally:con.close()

    def test_one_failed_host_connection_skips_other_agents_for_this_run(self):
        con,config=self.prepare_fixture();stats={}
        for spec in config['source_specs']:spec.pop('virtualbox_vm',None)
        try:
            with patch('scripts.agents_hub.transport.sync_source',side_effect=SSHUnavailableError('host unavailable')) as sync:
                sources=prepare_sources(con,config,stats)
            sync.assert_called_once();self.assertEqual(stats['source_errors'],1);self.assertEqual(stats['source_skips'],1)
            self.assertEqual(len(sources),1)
        finally:con.close()

    def test_source_error_does_not_mark_whole_host_unavailable(self):
        con,config=self.prepare_fixture();stats={}
        for spec in config['source_specs']:spec.pop('virtualbox_vm',None)
        try:
            with patch('scripts.agents_hub.transport.sync_source',side_effect=[RuntimeError('source failure'),config['source_specs'][2]]) as sync:
                sources=prepare_sources(con,config,stats)
            self.assertEqual(sync.call_count,2);self.assertEqual(len(sources),2);self.assertEqual(stats.get('source_skips',0),0)
        finally:con.close()

    def test_failed_initial_ssh_connection_has_host_error_type(self):
        proc=Mock(returncode=255,stdin=io.BytesIO(),stdout=io.BytesIO(),stderr=io.BytesIO())
        with patch('scripts.agents_hub.transport.subprocess.Popen',return_value=proc):
            with self.assertRaises(SSHUnavailableError):RemoteReader(self.spec,time.monotonic()+5)


    @unittest.skipUnless(os.name=='nt','Windows shell')
    def test_windows_cmd_wire_command(self):
        self.spec['shell']='cmd';(self.remote/'русский.jsonl').write_bytes(b'{}\n')
        result=sync_source(self.spec,self.data)
        self.assertEqual(len(result['paths']),1)
        self.assertIn('русский.jsonl',next(iter(result['origin_map'].values())))

    @unittest.skipUnless(os.name=='nt','Windows shell')
    def test_windows_powershell_wire_command(self):
        self.spec['shell']='powershell';(self.remote/'русский.jsonl').write_bytes(b'{}\n')
        result=sync_source(self.spec,self.data)
        self.assertEqual(len(result['paths']),1)

    @unittest.skipUnless(os.name=='nt','Windows shell')
    def test_windows_cmd_python_path_with_spaces(self):
        wrapper=self.root/'python with spaces.cmd'
        wrapper.write_text('@echo off\n"'+sys.executable+'" %*\n',encoding='utf-8')
        self.spec.update(shell='cmd',python=str(wrapper));(self.remote/'a.jsonl').write_bytes(b'{}\n')
        result=sync_source(self.spec,self.data)
        self.assertEqual(len(result['paths']),1)


if __name__=='__main__':unittest.main()
