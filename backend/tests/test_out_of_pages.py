"""An upload bigger than the pages left is refused with a 402 the upload page can turn into an offer."""
from app.models.credit import CreditTransaction
from app.models.project import TranslationProject
from tests.conftest import make_pdf


def _upload(client, user, path):
    with open(path, "rb") as f:
        return client.post("/projects/upload", headers=user["headers"], files={"file": ("doc.pdf", f, "application/pdf")})


def test_trial_upload_over_the_allowance_says_how_short_it_is(client, db, make_user, storage, tmp_path):
    user = make_user(plan="TRIAL", credits=3)

    r = _upload(client, user, make_pdf(tmp_path / "doc.pdf", pages=8))

    assert r.status_code == 402
    assert r.json() == {
        "detail": "This document has 8 pages and you have 3 pages left.",
        "code": "insufficient_credits",
        "pages_needed": 8,
        "pages_available": 3,
    }
    assert storage["objects"] == {}
    assert db.query(TranslationProject).count() == 0
    assert db.query(CreditTransaction).filter(CreditTransaction.type == "USAGE").count() == 0


def test_expired_trial_has_none_left(client, db, make_user, storage, tmp_path):
    user = make_user(plan="TRIAL", credits=3, expires_in_days=-1)

    r = _upload(client, user, make_pdf(tmp_path / "doc.pdf", pages=1))

    assert r.status_code == 402
    assert r.json()["detail"] == "This document has 1 page and you have none left."
    assert r.json()["pages_available"] == 0
    assert storage["objects"] == {}


def test_wallet_reports_what_an_upload_can_spend(client, make_user):
    live = make_user(plan="TRIAL", credits=3)
    ended = make_user(plan="TRIAL", credits=3, expires_in_days=-1)

    assert client.get("/billing/wallet", headers=live["headers"]).json()["spendable_credits"] == 3
    assert client.get("/billing/wallet", headers=ended["headers"]).json()["spendable_credits"] == 0


def test_upload_within_the_allowance_still_goes_through(client, make_user, storage, tmp_path):
    user = make_user(plan="TRIAL", credits=3)

    r = _upload(client, user, make_pdf(tmp_path / "doc.pdf", pages=3))

    assert r.status_code == 200
    assert r.json()["credits_used"] == 3
