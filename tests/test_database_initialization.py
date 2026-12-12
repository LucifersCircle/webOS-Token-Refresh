import hashlib
import os
from pathlib import Path
import sqlite3
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.request import urlopen

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
KEY = Fernet.generate_key().decode()
TOKEN = 'Cd' * 32


class DatabaseInitializationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / 'keys.db'

    def environment(self, **updates):
        env = os.environ.copy()
        env.update({'DB_FILE': str(self.database), 'ENCRYPTION_KEY': KEY})
        env.update(updates)
        return env

    def run_python(self, code, *, env=None, check=True):
        return subprocess.run(
            [sys.executable, '-c', code], cwd=ROOT,
            env=env or self.environment(), text=True, capture_output=True,
            timeout=20, check=check,
        )

    def test_fresh_and_preexisting_empty_databases_are_initialized(self):
        self.run_python('import app')
        with sqlite3.connect(self.database) as conn:
            self.assertIsNotNone(conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='keys'"
            ).fetchone())

        empty_db = Path(self.directory.name) / 'empty.db'
        with sqlite3.connect(empty_db):
            pass
        result = self.run_python(
            'import app', env=self.environment(DB_FILE=str(empty_db)),
        )
        self.assertEqual(result.returncode, 0)
        with sqlite3.connect(empty_db) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM keys').fetchone(), (0,))

    def test_reinitialization_preserves_existing_table_and_data(self):
        with sqlite3.connect(self.database) as conn:
            conn.execute('CREATE TABLE keys (id INTEGER PRIMARY KEY AUTOINCREMENT, encrypted_key BLOB NOT NULL, key_hash TEXT NOT NULL)')
            conn.execute('INSERT INTO keys (encrypted_key, key_hash) VALUES (?, ?)', (b'existing-ciphertext', 'existing-hash'))
        self.run_python('import app')
        with sqlite3.connect(self.database) as conn:
            self.assertEqual(conn.execute('SELECT encrypted_key, key_hash FROM keys').fetchone(), (b'existing-ciphertext', 'existing-hash'))

    def test_import_failure_prevents_application_start_and_logs_details(self):
        missing_parent = Path(self.directory.name) / 'missing' / 'keys.db'
        result = self.run_python(
            'import app', env=self.environment(DB_FILE=str(missing_parent)), check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Failed to initialize database', result.stderr)
        self.assertIn('keys.db', result.stderr)

    def test_task_runner_uses_shared_schema_and_reads_stored_ciphertext(self):
        encrypted = Fernet(KEY.encode()).encrypt(TOKEN.encode())
        with sqlite3.connect(self.database) as conn:
            conn.execute('CREATE TABLE keys (id INTEGER PRIMARY KEY AUTOINCREMENT, encrypted_key BLOB NOT NULL, key_hash TEXT NOT NULL)')
            conn.execute('INSERT INTO keys (encrypted_key, key_hash) VALUES (?, ?)', (encrypted, hashlib.sha256(TOKEN.encode()).hexdigest()))
        result = self.run_python(
            'import task_runner; rows = task_runner.fetch_encrypted_keys(0, 10); '
            'assert rows and task_runner.decrypt_key(rows[0]) == ' + repr(TOKEN)
        )
        self.assertEqual(result.returncode, 0)

    @unittest.skipUnless(shutil.which('gunicorn'), 'Gunicorn is not installed locally')
    def test_gunicorn_entrypoint_starts_multiple_workers_without_schema_conflicts(self):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        process = subprocess.Popen(
            ['gunicorn', '--preload', '--workers', '3', '--bind', f'127.0.0.1:{port}', 'app:app'],
            cwd=ROOT, env=self.environment(), stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True,
        )
        self.addCleanup(self.stop_process, process)
        deadline = time.monotonic() + 15
        last_error = None
        while time.monotonic() < deadline and process.poll() is None:
            try:
                with urlopen(f'http://127.0.0.1:{port}/', timeout=1) as response:
                    self.assertEqual(response.status, 200)
                    break
            except Exception as error:
                last_error = error
                time.sleep(0.1)
        else:
            output = process.stdout.read() if process.poll() is not None else ''
            self.fail(f'Gunicorn did not serve requests: {last_error}\n{output}')
        with sqlite3.connect(self.database) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM keys').fetchone(), (0,))

    @staticmethod
    def stop_process(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


if __name__ == '__main__':
    unittest.main()
