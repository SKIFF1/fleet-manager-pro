"""Compliance vault: versions and archiving, expiry states, holds that block dispatch."""
from datetime import date, timedelta

import pytest

from fleet_manager import vault
from fleet_manager.database import Database

TODAY = date.today()


def d(days: int) -> str:
    return (TODAY + timedelta(days=days)).isoformat()


@pytest.fixture
def db(tmp_path):
    x = Database(tmp_path / "fleet.db")
    x.user = {"id": 1, "username": "anna", "full_name": "Anna K", "role": "Admin"}
    x.x("INSERT INTO vehicles (reg, asset_code, truck_type) VALUES ('ABC 1234', 'HRS-001', 'Tractor_Horse')")
    x.x("INSERT INTO trailers (asset_code, plate) VALUES ('TRL-001', 'TR 1')")
    x.x("INSERT INTO drivers (name) VALUES ('Tendai Moyo')")
    return x


def test_renewal_archives_the_previous_version(db):
    first = vault.add_version(db, "vehicle", 1, "INSURANCE_SONAS", document_number="sn-111", expiry_date=d(10),
                              data=b"scan one", filename="ins1.jpg", capture_mode="SCAN")
    second = vault.add_version(db, "vehicle", 1, "INSURANCE_SONAS", document_number="SN-222", expiry_date=d(365),
                               data=b"scan two", filename="ins2.pdf")
    old, new = (db.one("SELECT * FROM compliance_documents WHERE id=?", (i,)) for i in (first, second))
    assert (old["status"], old["archived_by"], old["document_number"]) == ("EXPIRED_ARCHIVED", "Anna K", "SN-111")
    assert (new["status"], new["version"], new["previous_id"]) == ("ACTIVE", 2, first)
    assert new["sha256_hash"] == vault.documents.sha256(b"scan two") and new["file_size_bytes"] == 8
    assert db.one("SELECT sha256 FROM documents WHERE id=?", (new["document_id"],))["sha256"] == new["sha256_hash"]
    assert db.one("SELECT insurance_expiry FROM vehicles WHERE id=1")["insurance_expiry"] == d(365)
    assert [r["version"] for r in vault.history(db, "vehicle", 1, "INSURANCE_SONAS")] == [2, 1]


def test_validation(db):
    with pytest.raises(vault.VaultError, match="serial number"):
        vault.add_version(db, "vehicle", 1, "INSURANCE_SONAS", document_number=" ", expiry_date=d(5))
    with pytest.raises(vault.VaultError, match="expiry date"):
        vault.add_version(db, "vehicle", 1, "INSURANCE_SONAS", document_number="X1", expiry_date=None)
    with pytest.raises(vault.VaultError, match="not a trailer document"):
        vault.add_version(db, "trailer", 1, "INSURANCE_SONAS", document_number="X1", expiry_date=d(5))
    vault.add_version(db, "vehicle", 1, "CARTE_ROSE", document_number="CR-9", expiry_date=None)  # never expires


def test_states(db):
    assert vault.state(d(40))[0] == "VALID" and vault.state(d(30)) == ("EXPIRING_SOON", 30)
    assert vault.state(d(-1)) == ("EXPIRED", -1) and vault.state(None)[0] == "NO_EXPIRY"
    assert vault.state(d(5), "EXPIRED_ARCHIVED")[0] == "EXPIRED_ARCHIVED"


def test_expired_document_holds_and_blocks_dispatch(db):
    vault.add_version(db, "trailer", 1, "TRAILER_INSURANCE", document_number="TI-1", expiry_date=d(-3))
    vault.add_version(db, "driver", 1, "SIX_MONTH_REEVALUATION_CERT", document_number="EV-1", expiry_date=d(-1))
    vault.add_version(db, "vehicle", 1, "CONTROLE_TECHNIQUE", document_number="CT-1", expiry_date=d(4))
    counts = vault.check_expiries(db)
    assert counts == {"held": 2, "expiring": 1, "expired": 2}
    assert db.one("SELECT doc_hold FROM trailers WHERE id=1")["doc_hold"].startswith("DOCUMENT_HOLD: Trailer insurance TI-1")
    assert db.one("SELECT doc_hold FROM drivers WHERE id=1")["doc_hold"].startswith("EVALUATION_OVERDUE")
    blockers = vault.dispatch_blockers(db, 1, 1, 1, None, until=d(7))
    assert len(blockers) == 3  # trailer on hold, driver on hold, truck's CT expires during the trip
    assert "expires" in blockers[0] and "before the trip ends" in blockers[0]
    vault.add_version(db, "trailer", 1, "TRAILER_INSURANCE", document_number="TI-2", expiry_date=d(300))
    assert db.one("SELECT doc_hold FROM trailers WHERE id=1")["doc_hold"] == ""  # renewal lifts the hold
    assert vault.dispatch_blockers(db, 1, 1, None, None) == []


def test_missing_and_summary(db):
    assert "Insurance (SONAS)" in vault.missing(db, "vehicle", 1)
    assert "Cross-border permit" not in vault.missing(db, "vehicle", 1)  # not required
    vault.add_version(db, "vehicle", 1, "INSURANCE_SONAS", document_number="A", expiry_date=d(20))
    vault.add_version(db, "vehicle", 1, "INSURANCE_SONAS", document_number="B", expiry_date=d(200))
    s = vault.summary(db)
    assert (s["active"], s["archived"], s["expiring"]) == (1, 1, 0)
    assert vault.next_check_due(db)
    vault.check_expiries(db)
    assert not vault.next_check_due(db)
