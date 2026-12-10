import hashlib
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from webapp.accounts import AccountStore


class AccountStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "users"
        self.store = AccountStore(self.root)

    def tearDown(self):
        self.temporary.cleanup()

    def test_account_and_recovery_storage_permissions_are_private(self):
        recovery_directory = self.root.parent / "user_requests"

        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.store.database_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(recovery_directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.store.recovery_path.stat().st_mode & 0o777, 0o600)

    def _register(self, username, email=None):
        return self.store.register(
            first_name="Test", last_name="User", username=username,
            email=email if email is not None else f"{username.lower()}@example.test",
            phone="", password="correct horse battery staple", confirm_password="correct horse battery staple",
        )

    def test_registration_hashes_password_and_first_account_is_admin(self):
        user, token, csrf = self._register("first", "first@example.test")
        second, _, _ = self._register("second")

        self.assertTrue(user["is_admin"])
        self.assertFalse(second["is_admin"])
        self.assertNotEqual(token, csrf)
        account = next((self.root / "user_data").glob(f"*/{user['user_id']}"))
        config = __import__("json").loads((account / "config.json").read_text())
        self.assertIn("profile", config)
        auth = config["auth"]
        self.assertTrue(auth["password_hash"].startswith("scrypt$"))
        self.assertNotIn("correct horse battery staple", auth["password_hash"])

    def test_duplicate_username_or_email_is_rejected(self):
        self._register("first", "first@example.test")
        with self.assertRaisesRegex(ValueError, "already in use"):
            self._register("FIRST")
        with self.assertRaisesRegex(ValueError, "already in use"):
            self._register("third", "FIRST@example.test")

    def test_session_login_and_logout(self):
        user, token, _csrf = self._register("first")
        self.assertEqual(self.store.current_user(token)[0]["user_id"], user["user_id"])
        self.store.logout(token)
        self.assertEqual(self.store.current_user(token), (None, None))

        logged_in, new_token, _csrf, _duration = self.store.login("first", "correct horse battery staple")
        self.assertEqual(logged_in["user_id"], user["user_id"])
        self.assertNotEqual(token, new_token)
        with self.assertRaisesRegex(ValueError, "incorrect"):
            self.store.login("first", "incorrect password")

    def test_conversations_are_isolated_by_internal_user_id(self):
        first, _token, _csrf = self._register("first")
        second, _token, _csrf = self._register("second")
        chat = {"title": "Private chat", "messages": [{"role": "user", "text": "Secret"}]}

        first_saved = self.store.save_conversation(first["user_id"], chat)
        self.assertEqual(self.store.list_conversations(second["user_id"]), [])
        with self.assertRaisesRegex(ValueError, "not found"):
            self.store.load_conversation(second["user_id"], first_saved["id"])
        loaded = self.store.load_conversation(first["user_id"], first_saved["id"])
        self.assertEqual(loaded["messages"][0]["text"], "Secret")
        with self.assertRaisesRegex(ValueError, "Invalid conversation"):
            self.store.load_conversation(first["user_id"], "../../auth.json")

    def test_verified_contacts_are_required_for_automated_recovery_approval(self):
        admin, _token, _csrf = self._register("admin")
        user, _token, _csrf = self._register("member", "member@example.test")
        contact_challenge = self.store.request_email_verification(user["user_id"])
        self.store.verify_email(user["user_id"], contact_challenge["code"])
        request = self.store.request_recovery("member@example.test")

        with self.assertRaisesRegex(ValueError, "Verify ownership"):
            self.store.approve_recovery(request["request_id"], admin["user_id"])

        challenge = self.store.request_recovery_verification(request["request_id"], "email")
        self.assertEqual(challenge["destination"], "member@example.test")
        self.store.verify_recovery_request(request["request_id"], challenge["code"])
        self.assertTrue(next(
            item for item in self.store.list_recovery_requests()
            if item["request_id"] == request["request_id"]
        )["contact_verified"])
        self.assertTrue(self.store.approve_recovery(request["request_id"], admin["user_id"]))

    def test_account_deletion_removes_recovery_request_personal_data(self):
        user, _token, _csrf = self._register("private", "private@example.test")
        request = self.store.request_recovery("private@example.test", "private recovery message")

        self.store.delete_account(
            user["user_id"], "correct horse battery staple", user["username"],
        )

        self.assertFalse(any(
            item["request_id"] == request["request_id"]
            for item in self.store.list_recovery_requests()
        ))
        self.assertNotIn("private@example.test", self.store.recovery_path.read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ValueError, "not found"):
            self.store.export_user_data(user["user_id"])

    def test_recovery_token_is_admin_issued_expiring_and_single_use(self):
        admin, _token, _csrf = self._register("admin")
        user, _token, _csrf = self._register("member", "member@example.test")
        request = self.store.request_recovery("member@example.test", "I need account access.")
        self.assertTrue(request["accepted"])
        row = next(item for item in self.store.list_recovery_requests() if item["request_id"] == request["request_id"])
        self.assertEqual(row["user_id"], user["user_id"])
        self.assertEqual(row["request_status"], "pending")

        reset_token = self.store.approve_recovery(request["request_id"], admin["user_id"])
        self.assertEqual(
            self.store.list_admin_audit_history(admin["user_id"])[0]["action"],
            "recovery_approved",
        )
        self.store.reset_with_token(reset_token, "a new secure password", "a new secure password")
        self.assertEqual(self.store.current_user(_token), (None, None))
        with self.assertRaisesRegex(ValueError, "invalid or expired"):
            self.store.reset_with_token(reset_token, "another secure password", "another secure password")
        logged_in, _token, _csrf, _duration = self.store.login("member", "a new secure password")
        self.assertEqual(logged_in["user_id"], user["user_id"])

    def test_contact_verification_is_expiring_and_single_use(self):
        user, _token, _csrf = self._register("first", "first@example.test")
        challenge = self.store.request_email_verification(user["user_id"])
        self.assertEqual(len(challenge["code"]), 6)
        self.assertTrue(self.store.verify_email(user["user_id"], challenge["code"]))
        self.assertTrue(self.store.list_users()[0]["email_verified"])
        with self.assertRaisesRegex(ValueError, "invalid or expired"):
            self.store.verify_email(user["user_id"], challenge["code"])

        phone_user, _token, _csrf = self._register("second")
        self.store.update_profile(phone_user["user_id"], {"phone": "+1 555 123 4567"})
        challenge = self.store.request_phone_verification(phone_user["user_id"])
        with patch("webapp.accounts.time.time", return_value=challenge["expires_at"] + 1):
            with self.assertRaisesRegex(ValueError, "invalid or expired"):
                self.store.verify_phone(phone_user["user_id"], challenge["code"])

    def test_recovery_rate_limit_and_admin_audit_history(self):
        admin, _token, _csrf = self._register("admin")
        member, _token, _csrf = self._register("member", "member@example.test")
        for _ in range(5):
            self.store.request_recovery("member@example.test")
        with self.assertRaisesRegex(ValueError, "temporarily unavailable"):
            self.store.request_recovery("member@example.test")

        request = self.store.request_recovery("member")
        self.store.reject_recovery(request["request_id"], admin["user_id"])
        history = self.store.list_admin_audit_history(admin["user_id"])
        self.assertEqual(history[-1]["action"], "recovery_rejected")
        self.assertEqual(history[-1]["subject_user_id"], member["user_id"])
        with self.assertRaisesRegex(ValueError, "Administrator"):
            self.store.list_admin_audit_history(member["user_id"])

    def test_first_admin_can_initialize_and_rotate_hashed_sensitive_operation_keys(self):
        admin, _token, _csrf = self._register("admin")
        self.assertEqual(
            self.store.admin_keys_status(admin["user_id"]),
            {"configured": False, "can_bootstrap": True},
        )
        self.store.configure_admin_keys(
            admin["user_id"], "master key long enough 123", "access key long enough 456",
            bootstrap_password="correct horse battery staple",
        )
        self.assertEqual(
            self.store.admin_keys_status(admin["user_id"]),
            {"configured": True, "can_bootstrap": True},
        )
        self.assertEqual(
            self.store.verify_admin_access_key(admin["user_id"], "access key long enough 456", "users_read"),
            "access",
        )
        self.assertEqual(
            self.store.verify_admin_access_key(admin["user_id"], "master key long enough 123", "users_read"),
            "master",
        )
        with sqlite3.connect(self.store.database_path) as connection:
            row = connection.execute(
                "SELECT master_key_hash, access_key_hash FROM admin_keys",
            ).fetchone()
        self.assertNotIn("master key long enough 123", row[0])
        self.assertNotIn("access key long enough 456", row[1])
        with self.assertRaisesRegex(PermissionError, "current master key"):
            self.store.configure_admin_keys(
                admin["user_id"], "next master key long enough 1", "next access key long enough 2",
            )
        with self.assertRaisesRegex(PermissionError, "verification failed"):
            self.store.configure_admin_keys(
                admin["user_id"], "next master key long enough 1", "next access key long enough 2",
                current_master_key="access key long enough 456",
            )
        self.store.configure_admin_keys(
            admin["user_id"], "next master key long enough 1", "next access key long enough 2",
            current_master_key="master key long enough 123",
        )
        with self.assertRaisesRegex(PermissionError, "verification failed"):
            self.store.verify_admin_access_key(admin["user_id"], "access key long enough 456", "users_read")
        self.assertEqual(
            self.store.verify_admin_access_key(admin["user_id"], "next access key long enough 2", "users_read"),
            "access",
        )

    def test_admin_key_verification_throttles_repeated_failures(self):
        admin, _token, _csrf = self._register("admin")
        self.store.configure_admin_keys(
            admin["user_id"], "master key long enough 123", "access key long enough 456",
            bootstrap_password="correct horse battery staple",
        )
        for _ in range(5):
            with self.assertRaisesRegex(PermissionError, "verification failed"):
                self.store.verify_admin_access_key(admin["user_id"], "incorrect key", "users_read")
        with self.assertRaisesRegex(PermissionError, "temporarily unavailable"):
            self.store.verify_admin_access_key(admin["user_id"], "access key long enough 456", "users_read")

    def test_non_admin_cannot_inspect_or_initialize_admin_keys(self):
        admin, _token, _csrf = self._register("admin")
        member, _token, _csrf = self._register("member")
        with self.assertRaisesRegex(ValueError, "Administrator access is required"):
            self.store.admin_keys_status(member["user_id"])
        with self.assertRaisesRegex(ValueError, "Administrator access is required"):
            self.store.configure_admin_keys(
                member["user_id"], "master key long enough 123", "access key long enough 456",
            )

    def test_sessions_are_user_scoped_revocable_and_expire(self):
        first, token, _csrf = self._register("first")
        second, _other_token, _csrf = self._register("second")
        sessions = self.store.list_active_sessions(first["user_id"], token)
        self.assertEqual(len(sessions), 1)
        self.assertTrue(sessions[0]["current"])
        with self.assertRaisesRegex(ValueError, "not found"):
            self.store.revoke_session(second["user_id"], sessions[0]["session_id"])
        self.store.revoke_session(first["user_id"], sessions[0]["session_id"])
        self.assertEqual(self.store.current_user(token), (None, None))

        _user, expired_token, _csrf = self._register("third")
        with self.store._connect() as connection:
            connection.execute(
                "UPDATE sessions SET expires_at=0 WHERE token_hash=?",
                (hashlib.sha256(expired_token.encode()).hexdigest(),),
            )
        self.assertEqual(self.store.list_active_sessions(_user["user_id"]), [])
        self.assertEqual(self.store.current_user(expired_token), (None, None))

    def test_profile_preferences_export_and_confirmed_deletion(self):
        user, _token, _csrf = self._register("first", "first@example.test")
        self.store.verify_email(
            user["user_id"], self.store.request_email_verification(user["user_id"])["code"],
        )
        updated = self.store.update_profile(
            user["user_id"], {"first_name": "Updated", "email": "new@example.test"},
        )
        self.assertEqual(updated["first_name"], "Updated")
        self.assertFalse(updated["email_verified"])
        preferences = self.store.update_preferences(
            user["user_id"], {"theme": "light", "memory_enabled": True},
        )
        self.assertEqual(preferences["theme"], "light")

        second, _token, _csrf = self._register("second")
        with self.assertRaisesRegex(ValueError, "confirmation failed"):
            self.store.delete_account(second["user_id"], "correct horse battery staple", "wrong")
        exported = self.store.export_user_data(user["user_id"])
        self.assertEqual(exported["profile"]["email"], "new@example.test")
        self.assertEqual(exported["preferences"]["theme"], "light")
        self.store.delete_account(second["user_id"], "correct horse battery staple", "second")
        with self.assertRaisesRegex(ValueError, "not found"):
            self.store.export_user_data(second["user_id"])

    def test_memory_has_provenance_isolated_from_chats_and_deletable(self):
        user, _token, _csrf = self._register("first")
        other, _token, _csrf = self._register("second")
        with self.assertRaisesRegex(ValueError, "Enable personal memory"):
            self.store.add_memory(user["user_id"], "Remember this")
        self.store.update_preferences(user["user_id"], {"memory_enabled": True})
        entry = self.store.add_memory(user["user_id"], "Remember this", "user preference")
        self.assertEqual(entry["provenance"], "user preference")
        self.store.save_conversation(
            user["user_id"], {"messages": [{"role": "user", "text": "chat only"}]},
        )
        self.assertEqual(self.store.list_memory(other["user_id"]), [])
        exported = self.store.export_user_data(user["user_id"])
        self.assertEqual(exported["memory"], [entry])
        self.assertNotEqual(exported["conversations"][0]["messages"][0]["text"], entry["content"])
        self.store.delete_memory(user["user_id"], entry["memory_id"])
        self.assertEqual(self.store.list_memory(user["user_id"]), [])

    def test_existing_database_schema_is_migrated_without_losing_sessions(self):
        root = Path(self.temporary.name) / "legacy-users"
        root.mkdir()
        connection = sqlite3.connect(root / "accounts.sqlite3")
        connection.executescript("""
            CREATE TABLE users (
                user_id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                email TEXT UNIQUE COLLATE NOCASE, phone TEXT, created_at TEXT NOT NULL,
                account_status TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE sessions (
                token_hash TEXT PRIMARY KEY, csrf_token TEXT NOT NULL,
                user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                created_at REAL NOT NULL, expires_at REAL NOT NULL
            );
            INSERT INTO users VALUES ('usr_00000000000000000000000000000000', 'legacy', NULL, NULL, 'now', 'active', 1);
            INSERT INTO sessions VALUES ('legacy-hash', 'csrf', 'usr_00000000000000000000000000000000', 1, 9999999999);
        """)
        connection.close()

        migrated = AccountStore(root)
        with migrated._connect() as connection:
            user_columns = {row["name"] for row in connection.execute("PRAGMA table_info(users)")}
            session = connection.execute(
                "SELECT session_id FROM sessions WHERE token_hash='legacy-hash'",
            ).fetchone()
        self.assertIn("email_verified", user_columns)
        self.assertIn("phone_verified", user_columns)
        self.assertTrue(session["session_id"])


if __name__ == "__main__":
    unittest.main()
class LoginThrottleTests(unittest.TestCase):
    def test_failed_logins_lock_account(self):
        import tempfile
        from pathlib import Path
        from webapp.accounts import AccountStore, MAX_LOGIN_ATTEMPTS
        with tempfile.TemporaryDirectory() as td:
            store = AccountStore(Path(td) / "users")
            store.register(first_name="T", last_name="U", username="thr", email="thr@e.test",
                           phone="", password="correct horse battery staple",
                           confirm_password="correct horse battery staple")
            for _ in range(MAX_LOGIN_ATTEMPTS):
                try: store.login("thr", "wrong password")
                except Exception: pass
            with self.assertRaises(Exception):
                store.login("thr", "correct horse battery staple")
