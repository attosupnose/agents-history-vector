import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from scripts.agents_hub.db import initialize,connect
from scripts.agents_hub.vectors import configure_runtime,runtime_for,model_for

class RuntimeTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.db=Path(self.temp.name)/'logs.db';initialize(self.db)
    def tearDown(self):self.temp.cleanup()
    def test_execution_settings_do_not_replace_embedding_profile(self):
        cpu=configure_runtime({'database':str(self.db)})
        self.assertEqual(cpu,dict(device='cpu',threads=2,batch_size=32))
        con=connect(self.db)
        with con:con.execute("INSERT INTO semantic_profile VALUES('profile','original')")
        configure_runtime({'database':str(self.db),'vectors':dict(device='cuda',threads=1,batch_size=64)})
        self.assertEqual(runtime_for(self.db),dict(device='cuda',threads=1,batch_size=64))
        self.assertEqual(con.execute("SELECT value FROM semantic_profile WHERE key='profile'").fetchone()[0],'original');con.close()
    def test_missing_cuda_cannot_silently_use_cpu(self):
        configure_runtime({'database':str(self.db),'vectors':dict(device='cuda')})
        with patch('onnxruntime.get_available_providers',return_value=['CPUExecutionProvider']):
            with self.assertRaisesRegex(RuntimeError,'GPU CUDA'):model_for(self.db)
    def test_bad_device_rejected(self):
        with self.assertRaises(ValueError):configure_runtime({'database':str(self.db),'vectors':dict(device='unknown')})
