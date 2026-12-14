import base64
import json
import os
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen


@unittest.skipUnless(os.getenv("RUN_API_TESTS") == "1", "Requires an isolated demo API")
class APISecurityTests(unittest.TestCase):
    roles = ("technician", "zootechnician", "manager", "admin")
    confirm_path = "/alerts/C-001/confirm?alert_ts=2026-12-01T10:00:00Z"

    @classmethod
    def setUpClass(cls):
        cls.base_url = os.environ["API_TEST_URL"].rstrip("/")
        cls.passwords = {role: os.environ[f"API_{role.upper()}_PASSWORD"] for role in cls.roles}
        if not all(cls.passwords.values()):
            raise ValueError("All four demo passwords must be configured")

    def request(self, path, method="GET", credentials=None):
        headers = {}
        if credentials is not None:
            value = base64.b64encode(":".join(credentials).encode("ascii")).decode("ascii")
            headers["Authorization"] = f"Basic {value}"
        request = Request(self.base_url + path, headers=headers, method=method)
        try:
            with urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as response:
            with response:
                return response.code, json.load(response)

    def as_role(self, role, path, method="GET"):
        return self.request(path, method, (role, self.passwords[role]))

    def test_missing_credentials(self):
        for path, method in (("/alerts", "GET"), ("/audit", "GET"),
                             ("/workspace/session", "GET"), (self.confirm_path, "POST")):
            with self.subTest(path=path):
                self.assertEqual(self.request(path, method)[0], 401)

    def test_empty_password(self):
        for role in self.roles:
            with self.subTest(role=role):
                self.assertEqual(self.request("/alerts", credentials=(role, ""))[0], 401)

    def test_wrong_password(self):
        for role in self.roles:
            with self.subTest(role=role):
                wrong = self.passwords[role] + "-wrong"
                self.assertEqual(self.request("/alerts", credentials=(role, wrong))[0], 401)

    def test_unknown_user(self):
        self.assertEqual(self.request("/alerts", credentials=("unknown-test-user", "test-password"))[0], 401)

    def test_session_roles(self):
        for role in self.roles:
            with self.subTest(role=role):
                status, session = self.as_role(role, "/workspace/session")
                self.assertEqual(status, 200)
                self.assertEqual(session["username"], role)
                self.assertEqual(session["role"], role)
                self.assertEqual(session["can_confirm"], role != "manager")

    def test_read_access(self):
        for role in self.roles:
            for path in ("/alerts", "/cows/C-001"):
                with self.subTest(role=role, path=path):
                    self.assertEqual(self.as_role(role, path)[0], 200)

    def test_audit_access(self):
        for role in self.roles:
            with self.subTest(role=role):
                self.assertEqual(self.as_role(role, "/audit")[0], 200 if role == "admin" else 403)

    def test_confirmation_and_audit(self):
        status, before = self.as_role("admin", "/audit")
        self.assertEqual(status, 200)
        last_id = max((row["id"] for row in before), default=0)
        self.assertEqual(self.as_role("manager", self.confirm_path, "POST")[0], 403)
        status, first = self.as_role("technician", self.confirm_path, "POST")
        self.assertEqual(status, 200)
        self.assertIn(first["status"], ("success", "already_confirmed"))
        self.assertTrue(first["confirmed"])
        original = first["confirmed_by"]
        self.assertTrue(original)
        for role in ("zootechnician", "admin"):
            with self.subTest(role=role):
                status, repeated = self.as_role(role, self.confirm_path, "POST")
                self.assertEqual(status, 200)
                self.assertEqual(repeated["status"], "already_confirmed")
                self.assertTrue(repeated["confirmed"])
                self.assertEqual(repeated["confirmed_by"], original)
        status, audit = self.as_role("admin", "/audit")
        self.assertEqual(status, 200)
        events = {(row["username"], row["role"], row["outcome"]) for row in audit
                  if row["id"] > last_id and row["cow_id"] == "C-001"
                  and row["action"] == "confirm_alert"}
        self.assertTrue({("manager", "manager", "denied"),
                         ("technician", "technician", first["status"]),
                         ("zootechnician", "zootechnician", "already_confirmed"),
                         ("admin", "admin", "already_confirmed")} <= events)


if __name__ == "__main__":
    unittest.main()
