"""P3.1 live change-bids / pause — money-safe gates."""

from __future__ import annotations

from pathlib import Path

from review_processor import ads_wb

ROOT = Path(__file__).resolve().parents[1]
ADS_AP = (ROOT / "review_processor" / "ads_autopilot.py").read_text(encoding="utf-8")
ADS_WB = (ROOT / "review_processor" / "ads_wb.py").read_text(encoding="utf-8")
WEB_PY = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")


def test_writer_allows_pause_and_bids_guards() -> None:
    ro = ads_wb.WbAdsClient("t")
    wr = ads_wb.WbAdsClient("t", allow_write=True)
    # Read-only cannot pause/bids
    for meth, path, kwargs in [
        ("GET", "/adv/v0/pause", {"params": {"id": 1}}),
        ("PATCH", "/api/advert/v1/bids", {"body": {"bids": []}}),
        ("POST", "/api/advert/v1/bids", {"body": {"bids": []}}),
        ("GET", "/adv/v0/start", {"params": {"id": 1}}),
        ("POST", "/adv/v1/budget/deposit", {"body": {}}),
    ]:
        try:
            ro._request(meth, path, **kwargs)
            raise AssertionError(f"read-only allowed {path}")
        except RuntimeError as exc:
            assert "read-only" in str(exc)
    # Writer: pause path accepted by guard (network not hit); start/deposit still blocked
    # We only check the guard rejects forbidden paths before urlopen.
    try:
        wr._request("GET", "/adv/v0/start", params={"id": 1})
        raise AssertionError("start must stay forbidden")
    except RuntimeError as exc:
        assert "read-only" in str(exc)
    try:
        wr._request("POST", "/adv/v1/budget/deposit", body={})
        raise AssertionError("deposit must stay forbidden")
    except RuntimeError as exc:
        assert "read-only" in str(exc)
    # pause and bids are in allow lists
    assert "/adv/v0/pause" in ads_wb.WRITE_GET_PATHS
    assert "/api/advert/v1/bids" in ads_wb.WRITE_PATCH_PATHS
    assert "/api/advert/v1/bids" not in ads_wb.WRITE_POST_PATHS


def test_live_wiring() -> None:
    assert "def apply_live_decision(" in ADS_AP
    assert "allow_write=True" in ADS_AP
    assert "not force" in ADS_AP
    assert "set_write_enabled" in (ROOT / "review_processor" / "ads_sources.py").read_text(
        encoding="utf-8"
    )
    assert '/api/ads/sources/{source_id}/write' in WEB_PY
    assert "toggleAdsSourceWrite" in APP_JS
    assert "/adv/v0/start" in ads_wb.MUTATING_GET_PATHS
    assert "/adv/v0/start" not in ads_wb.WRITE_GET_PATHS
    assert "budget/deposit" not in ADS_AP
    assert "allow_write" in ADS_WB
