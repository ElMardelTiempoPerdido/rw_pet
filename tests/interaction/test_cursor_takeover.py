"""进程边界、硬超时和取消，不接管真实鼠标"""
import io
import json
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, PropertyMock, patch

from PySide6.QtWidgets import QApplication

from rw_creature_pet.interaction.cursor_fall import CursorFallConfig
from rw_creature_pet.interaction.cursor_takeover import CursorTakeover, worker_command


class CursorTakeoverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.worker = CursorTakeover()
        self.child = Mock()
        self.child.poll.return_value = None
        self.child.stdin = io.StringIO()
        self.child.stdout, self.child.stderr = io.StringIO(), io.StringIO()
        self.child.communicate.return_value = ('{"status": "completed"}', '')
        for patcher in (
            patch.object(CursorTakeover, 'available', new_callable=PropertyMock, return_value=True),
            patch('rw_creature_pet.interaction.cursor_takeover.subprocess.Popen', return_value=self.child),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.worker.close)

    def test_start_is_nonblocking_and_duplicate_start_is_ignored(self):
        self.assertTrue(self.worker.start(CursorFallConfig()))
        request = json.loads(self.child.stdin.getvalue())
        self.assertEqual(request['config']['maximum_seconds'], 3.)
        self.assertIn('start_deadline', request)
        self.child.communicate.assert_not_called()
        self.assertFalse(self.worker.start(CursorFallConfig()))
        self.assertTrue(self.worker.timer.isActive())
        self.child.poll.return_value = 0
        finished = []
        self.worker.finished.connect(finished.append)
        self.worker.poll()
        self.assertEqual(finished, ['completed'])
        self.assertIsNone(self.worker.process)
        self.assertFalse(self.worker.timer.isActive())

    def test_cancel_closes_pipe_then_kills_unresponsive_child_without_replay(self):
        self.worker.start(CursorFallConfig())
        pipe = self.child.stdin
        self.worker.cancel()
        self.assertTrue(pipe.closed)
        self.child.communicate.assert_not_called()
        self.worker.cancel()
        self.worker.deadline = 0.
        self.worker.poll()
        self.child.kill.assert_called_once()
        self.assertIsNone(self.worker.process)
        self.assertFalse(self.worker.timer.isActive())

    def test_worker_hard_timeout_and_close_always_kill_child(self):
        for force_timeout in (True, False):
            self.child.stdin = io.StringIO()
            self.child.stdout, self.child.stderr = io.StringIO(), io.StringIO()
            self.worker.start(CursorFallConfig())
            if force_timeout:
                self.worker.deadline = 0.
                self.worker.poll()
            else:
                self.worker.close()
            self.assertIsNone(self.worker.process)
        self.assertEqual(self.child.kill.call_count, 2)

    def test_failed_spawn_leaves_no_process_or_timer(self):
        with patch('rw_creature_pet.interaction.cursor_takeover.subprocess.Popen', side_effect=OSError('test')):
            with self.assertLogs('rw_creature_pet.interaction.cursor_takeover', level='ERROR'):
                self.assertFalse(self.worker.start(CursorFallConfig()))
        self.assertIsNone(self.worker.process)
        self.assertFalse(self.worker.timer.isActive())

    def test_source_and_packaged_commands(self):
        self.assertEqual(worker_command()[-2:], ['-m', 'rw_creature_pet.interaction.cursor_fall_worker'])
        with patch('sys.frozen', True, create=True):
            self.assertEqual(worker_command(), [sys.executable, '--cursor-fall-worker'])


class CursorWorkerEntryTests(unittest.TestCase):
    def test_expired_request_exits_without_hook_or_qt(self):
        request = json.dumps({'config': {}, 'start_deadline': 0.})+'\n'
        result = subprocess.run([sys.executable, '-X', 'utf8', '-m',
            'rw_creature_pet.interaction.cursor_fall_worker'], input=request, text=True,
            capture_output=True, timeout=5, cwd=Path(__file__).resolve().parents[2],
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {'status': 'start_expired'})

    def test_packaging_entry_dispatches_worker_without_starting_application(self):
        root = Path(__file__).resolve().parents[2]
        result = subprocess.run([sys.executable, '-X', 'utf8',
            str(root/'tools/packaging/bell_entry.py'), '--cursor-fall-worker'],
            input=json.dumps({'config': {}, 'start_deadline': 0.})+'\n', text=True,
            capture_output=True, timeout=5, cwd=root,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {'status': 'start_expired'})

    def test_parent_pipe_disconnect_cancels_worker_with_windowed_standard_streams(self):
        code = '''
import sys, time
from rw_creature_pet.interaction import cursor_fall_worker as worker
class Cursor:
    def run(self, config, *, allow_held_primary, cancelled):
        while not cancelled():
            time.sleep(.005)
        return {'status': 'cancelled', 'held': allow_held_primary, 'samples': [1]}
worker.WindowsCursor = Cursor
if sys.platform == 'win32':
    sys.stdin = sys.stdout = None
worker.main()
'''
        from time import monotonic
        result = subprocess.run([sys.executable, '-X', 'utf8', '-c', code],
            input=json.dumps({'config': {}, 'start_deadline': monotonic()+1.5})+'\n', text=True,
            capture_output=True, timeout=3, cwd=Path(__file__).resolve().parents[2],
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {'status': 'cancelled', 'held': True})


if __name__ == '__main__':
    unittest.main()
