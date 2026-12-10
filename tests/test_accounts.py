import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.security import HTTPBasicCredentials

from ekoniva.accounts import Account, password_digest, save_accounts
from ekoniva.api import health
from ekoniva.auth import get_current_user


class NamedAccountsTests(unittest.TestCase):
    def test_named_accounts_preserve_identity_and_allow_revocation(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "accounts.json"
            password = "sample-operator-password"
            salt = bytes.fromhex("a7" * 16)
            account = Account("technician", salt, password_digest(password, salt))
            save_accounts(path, {"operator-1": account})
            self.assertNotIn(password, path.read_text())
            with patch.dict(os.environ, {"API_USERS_FILE": str(path)}):
                credentials = HTTPBasicCredentials(username="operator-1", password=password)
                self.assertEqual(get_current_user(credentials), {"username": "operator-1", "role": "technician"})
                save_accounts(path, {})
                with self.assertRaises(HTTPException) as raised:
                    get_current_user(credentials)
                self.assertEqual(raised.exception.status_code, 401)

    def test_missing_account_file_does_not_enable_demo_passwords(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {
            "API_USERS_FILE": str(Path(directory) / "missing.json"), "API_TECHNICIAN_PASSWORD": "demo-password",
        }):
            credentials = HTTPBasicCredentials(username="technician", password="demo-password")
            with self.assertRaises(HTTPException) as raised:
                get_current_user(credentials)
            self.assertEqual(raised.exception.status_code, 503)
            with self.assertRaises(HTTPException) as not_ready:
                health()
            self.assertEqual(not_ready.exception.status_code, 503)
