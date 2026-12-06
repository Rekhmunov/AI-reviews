"""WB FBS: «Перенести в доставку» requires full KIZ/pick fill; owner bypass."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")


def test_move_delivery_has_stricter_kiz_gate_than_portal() -> None:
    assert "function _wbFbsKizOkForMove" in JS
    assert "function _wbFbsPickOkForMove" in JS
    assert "function _wbFbsMoveDeliveryGateItems" in JS
    assert "function _wbFbsMoveDeliveryGatesSatisfied" in JS
    kiz_move = JS[
        JS.find("function _wbFbsKizOkForMove") : JS.find("function _wbFbsKizOkForMove") + 500
    ]
    assert "_wbFbsKizOkForPortal(supply)" in kiz_move
    assert "_wbFbsComputeKizBtnProgress" in kiz_move
    assert "prog.done === prog.total" in kiz_move
    # Portal tone still ignores empty slots (unchanged).
    portal_ok = JS[
        JS.find("function _wbFbsKizOkForPortal") : JS.find("function _wbFbsKizOkForPortal") + 350
    ]
    assert "is-ok" in portal_ok
    assert "_wbFbsComputeKizBtnProgress" not in portal_ok


def test_move_delivery_tip_uses_move_gate_items() -> None:
    start = JS.find("function _wbFbsSyncMoveDeliveryBtn")
    end = JS.find("\nconst wbFbsMoveDeliveryModalState", start)
    sync = JS[start:end]
    assert "_wbFbsMoveDeliveryGateItems()" in sync
    assert "_wbFbsMoveDeliveryGatesSatisfied()" in sync
    assert "_wbFbsPortalGateItems()" not in sync
    # Tip can show while owner still can click.
    assert "if (!gatesOk)" in sync


def test_owner_bypasses_move_delivery_gates() -> None:
    can = JS[
        JS.find("function _wbFbsCanMoveToDelivery") : JS.find("function _wbFbsCanMoveToDelivery")
        + 700
    ]
    assert "isTenantOwner()" in can
    assert "_wbFbsMoveDeliveryGatesSatisfied()" in can
    # Owner return before gates; others use gates.
    owner_at = can.find("isTenantOwner()")
    gates_at = can.find("_wbFbsMoveDeliveryGatesSatisfied()")
    assert 0 <= owner_at < gates_at


def test_progress_sync_refreshes_move_delivery_btn() -> None:
    start = JS.find("function _wbFbsSyncKizPickBtnLabels")
    end = JS.find("\n/** Fire-and-forget", start)
    labels = JS[start:end]
    assert "_wbFbsSyncMoveDeliveryBtn()" in labels
    assert "Progress changes" in labels


def test_cache_bumped() -> None:
    assert "app.js?v=738" in HTML
