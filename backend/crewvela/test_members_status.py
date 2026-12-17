import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

_tmp = tempfile.TemporaryDirectory()
os.environ.setdefault('CREWVELA_DATA_DIR', _tmp.name)
import crewvela_adapter as adapter


class MemberStatusTests(unittest.TestCase):
    def test_local_command_check_does_not_claim_model_availability(self):
        output = io.StringIO()
        with patch.object(sys, 'argv', ['crewvela_adapter.py', 'members']), \
             patch.object(adapter.shutil, 'which', side_effect=lambda cmd, **_: '/bin/codex' if cmd == 'codex' else None), \
             patch.object(adapter.subprocess, 'run') as run, contextlib.redirect_stdout(output):
            adapter.main()
        run.assert_not_called()
        lines = output.getvalue().splitlines()
        codex = next(line for line in lines if line.startswith('codex '))
        qoder = next(line for line in lines if line.startswith('qoder-cn '))
        self.assertIn('找到 CLI', codex)
        self.assertIn('未找到 CLI', qoder)
        self.assertIn('调用均未验证', codex)
        self.assertNotIn('CN版可用', output.getvalue())


if __name__ == '__main__':
    unittest.main()
