"""
GitGuard – tests/test_hook_scripts.py
---------------------------------------
Pytest test suite for the hook validation scripts.

Tests:
    - commit_validator: valid/invalid formats, edge cases
    - secret_scanner:   pattern detection, whitelisting
    - file_size_checker: size threshold logic
    - send_results:     payload builder, offline queue

Run:
    pytest tests/ -v
    pytest tests/ -v --cov=hook_scripts --cov-report=term-missing
"""

import os
import sys
import json
import tempfile
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

# ── Path setup ─────────────────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "hook_scripts"))
sys.path.insert(0, str(PROJECT_ROOT / "api_client"))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))


# ══════════════════════════════════════════════════════════════════════════════
# commit_validator tests
# ══════════════════════════════════════════════════════════════════════════════

from commit_validator import validate_commit_message, run_check


class TestCommitValidatorCore:
    """Tests for the core validation logic (no git dependency)."""

    # ── PASSING cases ──────────────────────────────────────────────────────────

    def test_valid_basic_commit(self):
        result = validate_commit_message("feat: add user authentication module")
        assert result["status"] == "pass"
        assert result["violations"] == []

    def test_valid_commit_with_scope(self):
        result = validate_commit_message("fix(api): handle null response from payment gateway")
        assert result["status"] == "pass"
        assert result["parsed"]["type"]  == "fix"
        assert result["parsed"]["scope"] == "api"

    def test_valid_commit_with_body(self):
        msg = "feat(auth): add JWT login support\n\nThis commit adds JWT-based auth.\nUsers can now log in with tokens."
        result = validate_commit_message(msg)
        assert result["status"] == "pass"

    def test_all_allowed_types(self):
        types = ["feat","fix","docs","style","refactor","test",
                 "chore","perf","ci","build","revert"]
        for t in types:
            msg = f"{t}: implement meaningful change here"
            result = validate_commit_message(msg)
            assert result["status"] == "pass", f"Type '{t}' should pass but got: {result['violations']}"

    def test_breaking_change_exclamation(self):
        result = validate_commit_message("feat(api)!: remove legacy v1 endpoints")
        assert result["status"] == "pass"
        assert result["parsed"]["breaking_change"] is True

    def test_nested_scope(self):
        result = validate_commit_message("fix(auth/jwt): refresh token expiry logic")
        assert result["status"] == "pass"

    # ── FAILING cases ──────────────────────────────────────────────────────────

    def test_empty_message_fails(self):
        result = validate_commit_message("")
        assert result["status"] == "fail"
        assert any("empty" in v.lower() for v in result["violations"])

    def test_invalid_type_fails(self):
        result = validate_commit_message("WIP: working on feature")
        assert result["status"] == "fail"
        assert any("WIP" in v for v in result["violations"])

    def test_missing_colon_space_fails(self):
        result = validate_commit_message("feat add new feature here")
        assert result["status"] == "fail"

    def test_uppercase_type_fails(self):
        result = validate_commit_message("Feat: add new feature here")
        assert result["status"] == "fail"

    def test_subject_too_short_fails(self):
        result = validate_commit_message("fix: bug")
        assert result["status"] == "fail"
        assert any("short" in v.lower() for v in result["violations"])

    def test_subject_ends_with_period_fails(self):
        result = validate_commit_message("fix: resolve null pointer exception.")
        assert result["status"] == "fail"
        assert any("period" in v.lower() for v in result["violations"])

    def test_subject_starts_with_uppercase_fails(self):
        result = validate_commit_message("feat: Add new login page to dashboard")
        assert result["status"] == "fail"
        assert any("lowercase" in v.lower() for v in result["violations"])

    def test_subject_line_too_long_fails(self):
        long_subject = "x" * 73
        result = validate_commit_message(f"feat: {long_subject}")
        assert result["status"] == "fail"
        assert any("72" in v for v in result["violations"])

    def test_missing_blank_line_before_body_fails(self):
        msg = "feat: add new feature to system\nThis body starts without blank line."
        result = validate_commit_message(msg)
        assert result["status"] == "fail"
        assert any("blank line" in v.lower() for v in result["violations"])

    def test_multiple_violations_reported(self):
        # Both bad type AND uppercase subject
        result = validate_commit_message("WIP: Add stuff")
        assert result["status"] == "fail"
        assert len(result["violations"]) >= 2

    # ── Parsed output ──────────────────────────────────────────────────────────

    def test_parsed_fields_populated(self):
        result = validate_commit_message("refactor(db): simplify connection pool logic")
        assert result["parsed"]["type"]    == "refactor"
        assert result["parsed"]["scope"]   == "db"
        assert result["parsed"]["subject"] == "simplify connection pool logic"
        assert result["parsed"]["breaking_change"] is False


class TestCommitValidatorFileRead:
    """Tests for reading and validating from a commit message file."""

    def test_run_check_with_valid_file(self, tmp_path):
        msg_file = tmp_path / "COMMIT_EDITMSG"
        msg_file.write_text("feat(test): add pytest test suite for hooks")
        result = run_check(str(msg_file))
        assert result["status"] == "pass"
        assert result["hook_name"] == "commit_validator"

    def test_run_check_with_invalid_file(self, tmp_path):
        msg_file = tmp_path / "COMMIT_EDITMSG"
        msg_file.write_text("bad commit message without proper format")
        result = run_check(str(msg_file))
        assert result["status"] == "fail"

    def test_run_check_strips_comments(self, tmp_path):
        msg_file = tmp_path / "COMMIT_EDITMSG"
        msg_file.write_text(
            "feat(ci): add github actions workflow\n"
            "# Please enter the commit message.\n"
            "# Changes to be committed:\n"
            "#   modified:   .github/workflows/ci.yml\n"
        )
        result = run_check(str(msg_file))
        assert result["status"] == "pass"

    def test_run_check_missing_file(self):
        result = run_check("/nonexistent/path/COMMIT_EDITMSG")
        assert result["status"] == "fail"
        assert result["hook_name"] == "commit_validator"


# ══════════════════════════════════════════════════════════════════════════════
# secret_scanner tests
# ══════════════════════════════════════════════════════════════════════════════

from secret_scanner import scan_content, is_whitelisted, SECRET_PATTERNS


class TestSecretScannerPatterns:
    """Tests that secret patterns correctly detect and ignore secrets."""

    # ── True positives (should be detected) ───────────────────────────────────

    def test_detects_generic_api_key(self):
        findings = scan_content("test.py", 'api_key = "sk-abc123longenoughkey"')
        assert len(findings) > 0
        assert findings[0]["pattern_label"] == "Generic API Key Assignment"

    def test_detects_password_assignment(self):
        findings = scan_content("config.py", "password = 'supersecret123'")
        assert len(findings) > 0

    def test_detects_aws_access_key(self):
        findings = scan_content("config.py", "AKIAIOSFODNN7EXAMPLE")
        assert len(findings) > 0
        assert findings[0]["pattern_label"] == "AWS Access Key ID"

    def test_detects_pem_private_key(self):
        findings = scan_content("key.py", "-----BEGIN RSA PRIVATE KEY-----")
        assert len(findings) > 0
        assert findings[0]["pattern_label"] == "Private Key Header (PEM)"

    def test_detects_database_url_with_credentials(self):
        findings = scan_content(
            "settings.py",
            'DB = "postgresql://admin:password123@localhost:5432/mydb"'
        )
        assert len(findings) > 0

    def test_detects_github_token(self):
        findings = scan_content("ci.py", "token = ghp_abc123def456ghi789jkl012mno345pqr")
        assert len(findings) > 0

    def test_detects_jwt_token(self):
        findings = scan_content(
            "auth.py",
            "token = 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U'"
        )
        assert len(findings) > 0

    def test_detects_secret_key_assignment(self):
        findings = scan_content("app.py", "SECRET_KEY = 'my-very-secret-flask-key'")
        assert len(findings) > 0

    def test_finds_correct_line_number(self):
        content = "import os\n\napi_key = 'sk-longenoughtobecaught'\nprint('hello')"
        findings = scan_content("file.py", content)
        assert len(findings) > 0
        assert findings[0]["line_number"] == 3

    # ── True negatives (should NOT be detected) ────────────────────────────────

    def test_ignores_os_environ_reads(self):
        findings = scan_content("app.py", "api_key = os.environ.get('API_KEY')")
        assert len(findings) == 0

    def test_ignores_getenv_calls(self):
        findings = scan_content("config.py", "password = os.getenv('DB_PASSWORD')")
        assert len(findings) == 0

    def test_ignores_placeholder_comments(self):
        findings = scan_content("README.md", "# api_key = your_api_key_here  # example")
        assert len(findings) == 0

    def test_ignores_xxx_masked_values(self):
        findings = scan_content("config.py", "api_key = 'xxxxxxxxxxxxxxxx'")
        assert len(findings) == 0

    def test_clean_python_file_passes(self):
        content = """
import os
from flask import Flask

app = Flask(__name__)
SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-key")
DB_URL = os.environ.get("DATABASE_URL")

def get_user(user_id):
    return {"id": user_id, "name": "Test User"}
"""
        findings = scan_content("app.py", content)
        assert len(findings) == 0

    # ── Whitelist ──────────────────────────────────────────────────────────────

    def test_whitelist_dotenv_reference(self):
        assert is_whitelisted("from dotenv import load_dotenv") is True

    def test_whitelist_placeholder_comment(self):
        assert is_whitelisted("# api_key = your_api_key  # placeholder") is True


# ══════════════════════════════════════════════════════════════════════════════
# file_size_checker tests
# ══════════════════════════════════════════════════════════════════════════════

from file_size_checker import check_file_size, MAX_FILE_SIZE_BYTES


class TestFileSizeChecker:
    """Tests for the file size validation logic."""

    def test_small_file_passes(self, tmp_path):
        f = tmp_path / "small.py"
        f.write_text("print('hello world')")
        passed, size_mb = check_file_size(str(f))
        assert passed is True
        assert size_mb < MAX_FILE_SIZE_BYTES / (1024 * 1024)

    def test_large_file_fails(self, tmp_path):
        f = tmp_path / "large.bin"
        # Write 6MB of zeros
        f.write_bytes(b"\x00" * (6 * 1024 * 1024))
        passed, size_mb = check_file_size(str(f))
        assert passed is False
        assert size_mb > 5.0

    def test_exactly_5mb_passes(self, tmp_path):
        f = tmp_path / "exact.bin"
        f.write_bytes(b"\x00" * (5 * 1024 * 1024))
        passed, size_mb = check_file_size(str(f))
        assert passed is True

    def test_one_byte_over_limit_fails(self, tmp_path):
        f = tmp_path / "toobig.bin"
        f.write_bytes(b"\x00" * (MAX_FILE_SIZE_BYTES + 1))
        passed, size_mb = check_file_size(str(f))
        assert passed is False

    def test_nonexistent_file_skipped(self):
        passed, size_mb = check_file_size("/tmp/does_not_exist_gitguard.xyz")
        assert passed is True
        assert size_mb == 0.0

    def test_empty_file_passes(self, tmp_path):
        f = tmp_path / "empty.py"
        f.write_text("")
        passed, size_mb = check_file_size(str(f))
        assert passed is True
        assert size_mb == 0.0

    def test_size_reported_in_mb(self, tmp_path):
        f = tmp_path / "measured.bin"
        f.write_bytes(b"\x00" * (2 * 1024 * 1024))   # exactly 2MB
        passed, size_mb = check_file_size(str(f))
        assert passed is True
        assert abs(size_mb - 2.0) < 0.001


# ══════════════════════════════════════════════════════════════════════════════
# send_results / api_client tests
# ══════════════════════════════════════════════════════════════════════════════

from send_results import build_payload, write_to_offline_queue, send_hook_result


class TestSendResults:
    """Tests for the API client payload builder and transport."""

    def test_build_payload_required_fields(self):
        payload = build_payload(hook_name="test_runner", status="pass")
        assert payload["hook_name"] == "test_runner"
        assert payload["status"]    == "pass"
        assert "created_at"         in payload
        assert "client_version"     in payload

    def test_build_payload_defaults(self):
        payload = build_payload(hook_name="commit_validator", status="fail")
        assert isinstance(payload["violations"], list)
        assert isinstance(payload["details"],    dict)
        assert payload["source"] == ""
        assert payload["remote"] == ""

    def test_build_payload_with_violations(self):
        payload = build_payload(
            hook_name="secret_scanner",
            status="fail",
            violations=["file.py:12 → Secret found", "config.py:5 → Password found"],
        )
        assert len(payload["violations"]) == 2
        assert "file.py:12" in payload["violations"][0]

    def test_build_payload_with_all_fields(self):
        payload = build_payload(
            hook_name   = "commit_validator",
            status      = "pass",
            message     = "All checks passed",
            source      = "commit-msg",
            remote      = "origin",
            violations  = [],
            details     = {"type": "feat", "scope": "auth"},
            commit_type = "feat",
            branch      = "feature/login",
        )
        assert payload["commit_type"] == "feat"
        assert payload["branch"]      == "feature/login"
        assert payload["details"]["type"] == "feat"

    def test_build_payload_created_at_is_iso_string(self):
        from datetime import datetime
        payload = build_payload(hook_name="file_size_checker", status="pass")
        # Should parse without exception
        dt = datetime.fromisoformat(payload["created_at"].replace("Z", "+00:00"))
        assert dt is not None

    def test_offline_queue_written_on_failure(self, tmp_path, monkeypatch):
        """When API is unreachable, payload should be written to offline queue."""
        offline_path = tmp_path / "offline_queue.jsonl"
        monkeypatch.setattr("send_results.OFFLINE_LOG", offline_path)

        payload = build_payload(hook_name="test_runner", status="fail")
        write_to_offline_queue(payload)

        assert offline_path.exists()
        lines = offline_path.read_text().strip().splitlines()
        assert len(lines) == 1

        stored = json.loads(lines[0])
        assert stored["hook_name"] == "test_runner"
        assert stored["status"]    == "fail"

    def test_offline_queue_appends_multiple(self, tmp_path, monkeypatch):
        offline_path = tmp_path / "offline_queue.jsonl"
        monkeypatch.setattr("send_results.OFFLINE_LOG", offline_path)

        for i in range(3):
            payload = build_payload(hook_name=f"hook_{i}", status="pass")
            write_to_offline_queue(payload)

        lines = offline_path.read_text().strip().splitlines()
        assert len(lines) == 3

    def test_send_hook_result_returns_false_when_api_down(self, monkeypatch):
        """send_hook_result must not raise — only return False when API is down."""
        monkeypatch.setattr(
            "send_results._post_with_retry",
            lambda url, payload, **kw: (False, None)
        )
        monkeypatch.setattr(
            "send_results.write_to_offline_queue",
            lambda p: None
        )
        result_data = {
            "hook_name":  "secret_scanner",
            "status":     "fail",
            "violations": ["some violation"],
        }
        ok = send_hook_result(result_data, api_url="http://localhost:9999", silent=True)
        assert ok is False


# ══════════════════════════════════════════════════════════════════════════════
# backend/models tests (no Flask app context needed)
# ══════════════════════════════════════════════════════════════════════════════

class TestModels:
    """Tests for database model functions using a temp database."""

    @pytest.fixture(autouse=True)
    def use_temp_db(self, tmp_path, monkeypatch):
        """Redirect all DB operations to a temp file for isolation."""
        temp_db = str(tmp_path / "test_results.db")
        monkeypatch.setenv("GITGUARD_DB_PATH", temp_db)
        import models
        monkeypatch.setattr(models, "DB_PATH", temp_db)
        models.init_db()
        yield
        # Cleanup is automatic (tmp_path is removed by pytest)

    def test_init_db_creates_table(self):
        import models
        conn = models.get_connection()
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='hook_results'"
        ).fetchone()
        conn.close()
        assert row is not None

    def test_insert_and_retrieve_result(self):
        import models
        data = {
            "hook_name":  "secret_scanner",
            "status":     "fail",
            "message":    "Test violation",
            "violations": ["file.py:5 → API key found"],
            "details":    {"file": "file.py"},
            "source":     "pre-commit",
            "branch":     "main",
        }
        record = models.insert_result(data)
        assert record["id"] is not None
        assert record["hook_name"] == "secret_scanner"
        assert record["status"]    == "fail"
        assert isinstance(record["violations"], list)
        assert len(record["violations"]) == 1

    def test_get_result_by_id(self):
        import models
        data = {"hook_name": "commit_validator", "status": "pass", "branch": "dev"}
        inserted = models.insert_result(data)
        fetched  = models.get_result_by_id(inserted["id"])
        assert fetched is not None
        assert fetched["id"] == inserted["id"]

    def test_get_result_by_invalid_id(self):
        import models
        result = models.get_result_by_id(99999)
        assert result is None

    def test_get_all_results_returns_list(self):
        import models
        models.insert_result({"hook_name": "test_runner", "status": "pass"})
        models.insert_result({"hook_name": "secret_scanner", "status": "fail"})
        results = models.get_all_results()
        assert isinstance(results, list)
        assert len(results) == 2

    def test_get_all_results_filter_by_status(self):
        import models
        models.insert_result({"hook_name": "hook_a", "status": "pass"})
        models.insert_result({"hook_name": "hook_b", "status": "fail"})
        models.insert_result({"hook_name": "hook_c", "status": "fail"})
        fails = models.get_all_results(status="fail")
        assert len(fails) == 2
        assert all(r["status"] == "fail" for r in fails)

    def test_violations_deserialized_as_list(self):
        import models
        data = {
            "hook_name":  "secret_scanner",
            "status":     "fail",
            "violations": ["issue one", "issue two", "issue three"],
        }
        record = models.insert_result(data)
        assert isinstance(record["violations"], list)
        assert len(record["violations"]) == 3

    def test_delete_result(self):
        import models
        record = models.insert_result({"hook_name": "hook_x", "status": "pass"})
        deleted = models.delete_result(record["id"])
        assert deleted is True
        assert models.get_result_by_id(record["id"]) is None

    def test_delete_nonexistent_returns_false(self):
        import models
        result = models.delete_result(99999)
        assert result is False

    def test_clear_all_results(self):
        import models
        for _ in range(5):
            models.insert_result({"hook_name": "hook_y", "status": "pass"})
        count = models.clear_all_results()
        assert count == 5
        assert models.get_total_count() == 0

    def test_validate_payload_valid(self):
        import models
        ok, msg = models.validate_payload({"hook_name": "secret_scanner", "status": "pass"})
        assert ok is True
        assert msg == ""

    def test_validate_payload_missing_hook_name(self):
        import models
        ok, msg = models.validate_payload({"status": "pass"})
        assert ok is False
        assert "hook_name" in msg

    def test_validate_payload_invalid_status(self):
        import models
        ok, msg = models.validate_payload({"hook_name": "secret_scanner", "status": "invalid"})
        assert ok is False
        assert "invalid" in msg


# ══════════════════════════════════════════════════════════════════════════════
# Integration smoke test
# ══════════════════════════════════════════════════════════════════════════════

class TestIntegration:
    """End-to-end smoke tests for the validation pipeline."""

    def test_full_commit_pipeline_pass(self, tmp_path):
        """Simulates a valid commit: good message, no secrets in clean file."""
        # 1. Write a clean Python file
        clean_file = tmp_path / "utils.py"
        clean_file.write_text(
            "import os\n\n"
            "def get_key():\n"
            "    return os.environ.get('API_KEY')\n"
        )

        # 2. Validate commit message
        msg_file = tmp_path / "COMMIT_EDITMSG"
        msg_file.write_text("feat(utils): add api key helper using env vars")
        commit_result = run_check(str(msg_file))
        assert commit_result["status"] == "pass"

        # 3. Scan file for secrets
        content = clean_file.read_text()
        findings = scan_content(str(clean_file), content)
        assert len(findings) == 0

        # 4. Check file size
        passed, size_mb = check_file_size(str(clean_file))
        assert passed is True

    def test_full_commit_pipeline_fail(self, tmp_path):
        """Simulates a bad commit: wrong message format + hardcoded secret."""
        # 1. Write a file with hardcoded secret
        dirty_file = tmp_path / "config.py"
        dirty_file.write_text('api_key = "sk-reallyLongSecretKeyThatShouldNotBeHere"\n')

        # 2. Validate bad commit message
        msg_file = tmp_path / "COMMIT_EDITMSG"
        msg_file.write_text("Update stuff")
        commit_result = run_check(str(msg_file))
        assert commit_result["status"] == "fail"

        # 3. Scan for secrets — should fail
        content = dirty_file.read_text()
        findings = scan_content(str(dirty_file), content)
        assert len(findings) > 0
