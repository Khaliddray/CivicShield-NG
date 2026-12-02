#!/usr/bin/env python3
"""Master end-to-end acceptance tests, split into one test per workflow A–G.

The workflows form a real lifecycle, so shared prerequisites are established
once in `setUpClass` and the resulting artifacts are asserted by seven separate
test methods. This gives per-workflow pass/fail granularity instead of a single
opaque "master" test.

IMPORTANT: `backend/tests/conftest.py` (pytest) and `run_tests.py` (unittest)
point DATABASE_URL/UPLOAD_DIR at temporary directories before backend modules
are imported. These tests never touch the developer's civicshield.db/uploads.
"""

import sys
import uuid
import unittest
from pathlib import Path
from fastapi.testclient import TestClient

workspace_dir = Path(__file__).resolve().parent.parent.parent
for p in (str(workspace_dir),):
    if p not in sys.path:
        sys.path.insert(0, p)

from backend.app.main import app
from backend.app.core.init_db import init_database
from backend.app.core.database import SessionLocal
from backend.app.modules.auth.service import AuthService
from backend.app.common.enums import UserRoleType


class MasterE2EAcceptanceSuite(unittest.TestCase):
    """Verifies Master Acceptance Criteria Workflows A through G independently."""

    @classmethod
    def setUpClass(cls):
        init_database()
        cls.client = TestClient(app)

        with SessionLocal() as db:
            cls.officer_email = f"lead_officer_{uuid.uuid4().hex[:6]}@civicshield.ng"
            cls.password = "NationalSecurity2026!"
            cls.officer = AuthService.register_user(
                db=db,
                request=type("Req", (), {
                    "email": cls.officer_email,
                    "password": cls.password,
                    "full_name": "Dr. Aisha Bello (Lead Verifier)",
                    "phone_number": "+2348031112233",
                    "state_of_residence": "Federal Capital Territory",
                })(),
                role_name=UserRoleType.VERIFICATION_OFFICER.value,
            )
            cls.sec_email = f"lead_sec_{uuid.uuid4().hex[:6]}@civicshield.ng"
            cls.sec_officer = AuthService.register_user(
                db=db,
                request=type("Req", (), {
                    "email": cls.sec_email,
                    "password": cls.password,
                    "full_name": "Engr. Emeka Okafor (Cybersecurity)",
                    "phone_number": "+2348094445566",
                    "state_of_residence": "Lagos",
                })(),
                role_name=UserRoleType.SECURITY_OFFICER.value,
            )
            # Dual-key rule: a second, independent approver in an authorised
            # role must broadcast the alert drafted by the verification officer.
            cls.admin_email = f"lead_admin_{uuid.uuid4().hex[:6]}@civicshield.ng"
            cls.admin = AuthService.register_user(
                db=db,
                request=type("Req", (), {
                    "email": cls.admin_email,
                    "password": cls.password,
                    "full_name": "Dr. Ngozi Adeyemi (Administrator)",
                    "phone_number": "+2348067778899",
                    "state_of_residence": "Federal Capital Territory",
                })(),
                role_name=UserRoleType.ADMINISTRATOR.value,
            )

        res_off = cls.client.post(
            "/api/v1/auth/login", json={"email": cls.officer_email, "password": cls.password}
        )
        assert res_off.status_code == 200, res_off.text
        cls.officer_token = res_off.json()["data"]["access_token"]

        res_sec = cls.client.post(
            "/api/v1/auth/login", json={"email": cls.sec_email, "password": cls.password}
        )
        assert res_sec.status_code == 200, res_sec.text
        cls.sec_token = res_sec.json()["data"]["access_token"]

        res_admin = cls.client.post(
            "/api/v1/auth/login", json={"email": cls.admin_email, "password": cls.password}
        )
        assert res_admin.status_code == 200, res_admin.text
        cls.admin_token = res_admin.json()["data"]["access_token"]

        cls.doc_code = f"INEC-2026-GAZ-{uuid.uuid4().hex[:4].upper()}"
        cls.doc_suffix = uuid.uuid4().hex[:6]
        doc_res = cls.client.post(
            "/api/v1/registry/documents",
            headers={"Authorization": f"Bearer {cls.officer_token}"},
            json={
                "document_code": cls.doc_code,
                "title": f"Official Schedule: Kano State Polls Remain Saturday ({cls.doc_suffix})",
                "issuing_institution": "Independent National Electoral Commission",
                "content_text": (
                    f"INEC confirms all polling units across all 44 LGAs in Kano State open 8:30 AM "
                    f"Saturday. Ref {cls.doc_suffix}. No postponement has been sanctioned."
                ),
                "summary": "Official affirmation that election date in Kano State remains unchanged.",
            },
        )
        assert doc_res.status_code == 201, doc_res.text
        cls.official_doc = doc_res.json()["data"]
        cls.artifacts = cls._execute_chain()

    @classmethod
    def _execute_chain(cls):
        """Run the shared lifecycle once; each test asserts one recorded stage."""
        a = {}
        res_a = cls.client.post("/api/v1/reports/submit", data={
            "content_text": (
                f"BREAKING: Voting across Kano State has been postponed to Monday due to "
                f"logistics! Notice code {cls.doc_code}."
            ),
            "source_platform": "WHATSAPP",
            "source_url": "https://chat.whatsapp.com/sample-election-group",
            "nigerian_state": "Kano",
        })
        assert res_a.status_code == 201, res_a.text
        a["submission"] = res_a.json()["data"]
        a["report_ref"] = a["submission"]["reference_number"]
        a["report_id"] = a["submission"]["id"]
        a["track"] = cls.client.get(f"/api/v1/reports/track/{a['report_ref']}")

        res_b = cls.client.post(
            f"/api/v1/ai/reports/{a['report_id']}/analyze",
            headers={"Authorization": f"Bearer {cls.officer_token}"},
        )
        assert res_b.status_code == 200, res_b.text
        a["claims"] = res_b.json()["data"]
        a["claim_id"] = a["claims"][0]["id"]

        a["queue"] = cls.client.get(
            "/api/v1/verification/queue",
            headers={"Authorization": f"Bearer {cls.officer_token}"},
        )
        res_c = cls.client.post(
            "/api/v1/verification/decisions",
            headers={"Authorization": f"Bearer {cls.officer_token}"},
            json={
                "claim_id": a["claim_id"],
                "decision": "CONTRADICTED",
                "justification_notes": (
                    "Claim directly contradicts certified official gazette. Polling proceeds "
                    "on Saturday as scheduled."
                ),
                "public_clarification": (
                    "INEC has issued official confirmation that elections will proceed on "
                    "Saturday as originally scheduled across all LGAs."
                ),
                "official_document_id": cls.official_doc["id"],
                "evidence_sources_consulted": [cls.official_doc["document_code"]],
            },
        )
        assert res_c.status_code == 201, res_c.text
        a["decision"] = res_c.json()["data"]

        res_d = cls.client.post(
            "/api/v1/alerts",
            headers={"Authorization": f"Bearer {cls.officer_token}"},
            json={
                "title": "FALSE POSTPONEMENT CLAIM: Kano State Voting Proceeds on Saturday",
                "summary": "Rumours of Kano election postponement to Monday are false and misleading.",
                "full_clarification": (
                    "INEC confirmed voting across all 44 Kano LGAs takes place Saturday 8:30 AM "
                    "without postponement."
                ),
                "severity": "CRITICAL",
                "category": "CONFIRMED_MISINFORMATION",
                "target_scope": "STATE_SPECIFIC",
                "target_states": ["Kano"],
                "verification_record_id": a["decision"]["id"],
            },
        )
        assert res_d.status_code == 201, res_d.text
        a["alert"] = res_d.json()["data"]

        a["approval"] = cls.client.post(
            f"/api/v1/alerts/{a['alert']['id']}/approve",
            headers={"Authorization": f"Bearer {cls.admin_token}"},
        )
        a["feed"] = cls.client.get("/api/v1/alerts/active?state=Kano")
        a["ledger"] = cls.client.post(
            "/api/v1/security/audit-logs/verify-ledger",
            headers={"Authorization": f"Bearer {cls.sec_token}"},
        )

        cls.client.post("/api/v1/reports", data={
            "content_text": (
                f"BREAKING: Voting across Kano State has been postponed to Monday due to "
                f"logistics! Notice code {cls.doc_code}. Same circular now circulating in Jigawa."
            ),
            "source_platform": "TELEGRAM",
            "nigerian_state": "Jigawa",
        })
        cls.client.post(
            "/api/v1/narratives/scan",
            headers={"Authorization": f"Bearer {cls.officer_token}"},
        )
        a["clusters"] = cls.client.get(
            "/api/v1/narratives/clusters",
            headers={"Authorization": f"Bearer {cls.officer_token}"},
        )
        a["graph"] = cls.client.get(
            "/api/v1/narratives/graph",
            headers={"Authorization": f"Bearer {cls.officer_token}"},
        )
        return a

    def test_workflow_a_citizen_submission_and_tracking(self):
        a = self.artifacts
        self.assertTrue(a["report_ref"].startswith("CS-2026"))
        self.assertEqual(a["submission"]["nigerian_state"], "Kano")
        self.assertEqual(a["track"].status_code, 200)
        self.assertEqual(a["track"].json()["data"]["reference_number"], a["report_ref"])

    def test_workflow_b_ai_triage_preserves_human_authority(self):
        a = self.artifacts
        self.assertGreaterEqual(len(a["claims"]), 1)
        claim = a["claims"][0]
        self.assertIn("claim_text", claim)
        self.assertIn("ai_suggested_status", claim)
        self.assertTrue(claim["requires_human_review"], "AI must not make final rulings")

    def test_workflow_c_officer_records_contradicted_finding(self):
        a = self.artifacts
        self.assertEqual(a["queue"].status_code, 200)
        self.assertGreaterEqual(len(a["queue"].json()["data"]), 1)
        self.assertEqual(a["decision"]["decision"], "CONTRADICTED")
        self.assertEqual(a["decision"]["official_document_id"], self.official_doc["id"])

    def test_workflow_d_alert_draft_is_pending(self):
        a = self.artifacts
        self.assertTrue(a["alert"]["alert_reference"].startswith("WARN-2026-"))
        self.assertEqual(a["alert"]["status"], "PENDING_APPROVAL")

    def test_workflow_e_dual_key_approval_broadcasts(self):
        a = self.artifacts
        self.assertEqual(a["approval"].status_code, 200)
        self.assertEqual(a["approval"].json()["data"]["status"], "ACTIVE")
        self.assertEqual(a["feed"].status_code, 200)
        self.assertTrue(any(x["id"] == a["alert"]["id"] for x in a["feed"].json()["data"]))

    def test_workflow_f_ledger_integrity_from_genesis(self):
        a = self.artifacts
        self.assertEqual(a["ledger"].status_code, 200)
        result = a["ledger"].json()["data"]
        self.assertTrue(result["is_valid"])
        self.assertGreater(result["total_entries_verified"], 0)
        self.assertTrue(result["first_verified_hash"])
        self.assertTrue(result["latest_verified_hash"])

    def test_workflow_g_narrative_clusters_and_graph(self):
        a = self.artifacts
        self.assertEqual(a["clusters"].status_code, 200)
        self.assertGreaterEqual(len(a["clusters"].json()["data"]), 1)
        self.assertEqual(a["graph"].status_code, 200)
        graph = a["graph"].json()["data"]
        self.assertIn("nodes", graph)
        self.assertIn("edges", graph)


if __name__ == "__main__":
    unittest.main(verbosity=2)
