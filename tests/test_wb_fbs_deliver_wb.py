"""WB FBS handover uses shipping method, waybill and deliver in that order."""

from __future__ import annotations

from review_processor import wb_fbs_deliver as deliver


class _Client:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def get_supply(self, supply_id: str) -> dict:
        self.calls.append("get_supply")
        return {"cargoType": 1, "done": "deliver" in self.calls}

    def get_supply_boxes(self, supply_id: str) -> list:
        self.calls.append("boxes")
        return [{"id": "box"}]

    def set_shipping_method(self, item: dict) -> dict:
        self.calls.append("shipping")
        assert item["shippingType"] == "transportCompany"
        assert item["shippingDt"] == "2026-12-26"
        return {"results": [{"success": True, "supplyId": item["supplyId"]}]}

    def set_supply_waybill(self, supply_id: str, waybill_uuid: str) -> dict:
        self.calls.append("waybill")
        return {"results": [{"success": True}]}

    def get_waybill_status(self, supply_id: str) -> dict:
        self.calls.append("status")
        return {"results": [{"success": True, "status": "complete"}]}

    def get_orders_meta(self, order_ids: list[int]) -> list:
        self.calls.append("meta")
        return [{"id": order_ids[0], "metaDetails": [{"key": "sgtin", "decision": "filled"}]}]

    def deliver_supply(self, supply_id: str) -> None:
        self.calls.append("deliver")


def test_meta_blockers_stop_before_deliver(monkeypatch) -> None:
    client = _Client()
    def _meta(order_ids):
        client.calls.append("meta")
        return [{"id": 1, "metaDetails": [{"key": "sgtin", "decision": "required"}]}]

    client.get_orders_meta = _meta  # type: ignore[method-assign]
    monkeypatch.setattr(deliver, "_supply_order_ids", lambda *args, **kwargs: [1])
    monkeypatch.setattr(
        deliver.wb_fbs,
        "move_supply_to_delivery",
        lambda *args, **kwargs: {"moved": 1},
    )
    try:
        deliver.deliver_supply_on_wb(
            None,  # type: ignore[arg-type]
            client,  # type: ignore[arg-type]
            user_id=1,
            source_id=1,
            supply_id="WB-GI-1",
            shipping_dt="2026-12-26",
            shipping_point_id=10,
            shipping_type="selfShipping",
            office_type="sc",
        )
    except ValueError as exc:
        assert "Маркировка" in str(exc)
    else:
        raise AssertionError("deliver must stop on incomplete marking")
    assert "meta" in client.calls
    assert "shipping" not in client.calls
    assert "deliver" not in client.calls


def test_transport_company_sets_waybill_before_deliver(monkeypatch) -> None:
    client = _Client()
    monkeypatch.setattr(deliver, "_supply_order_ids", lambda *args, **kwargs: [7])
    monkeypatch.setattr(
        deliver.wb_fbs,
        "move_supply_to_delivery",
        lambda *args, **kwargs: {"moved": 1},
    )
    out = deliver.deliver_supply_on_wb(
        None,  # type: ignore[arg-type]
        client,  # type: ignore[arg-type]
        user_id=1,
        source_id=1,
        supply_id="WB-GI-1",
        shipping_dt="2026-12-26",
        shipping_point_id=10,
        shipping_type="transportCompany",
        office_type="sc",
        waybill_uuid="550e8400-e29b-41d4-a716-446655440000",
    )
    assert out["ok"] is True
    assert client.calls.index("meta") < client.calls.index("shipping")
    assert client.calls.index("shipping") < client.calls.index("waybill")
    assert client.calls.index("waybill") < client.calls.index("status")
    assert client.calls.index("status") < client.calls.index("deliver")


def test_shipping_points_come_from_warehouse_city(monkeypatch) -> None:
    class Client:
        def get_supply(self, supply_id: str) -> dict:
            return {
                "cargoType": 1,
                "shippingPointId": 20,
                "isPickupPointShipmentAllowed": True,
            }

        def get_seller_warehouses(self) -> list:
            return [{"id": 7, "officeId": 3, "name": "Кинешма"}]

        def get_wb_offices(self) -> list:
            return [{"id": 3, "city": "Кинешма", "name": "Кинешма"}]

        def get_shipping_points(self, supply_id: str, *, city: str, office_type: str, shipping_dt: str = "") -> list:
            assert city == "Кинешма"
            if office_type == "sc":
                return [{"id": 20, "name": "СЦ", "address": "Кинешма", "officeType": "sc", "available": True}]
            if office_type == "sw":
                return [{"id": 21, "name": "Склад", "address": "Кинешма", "officeType": "sw", "available": True}]
            if office_type == "pp":
                return [{"id": 30, "name": "ПВЗ", "address": "Кинешма", "officeType": "pp", "available": True}]
            return []

    monkeypatch.setattr(deliver, "_supply_warehouse_refs", lambda *args, **kwargs: (7, 0))
    monkeypatch.setattr(deliver.time, "sleep", lambda *_args, **_kwargs: None)
    out = deliver.shipping_points_for_supply(
        None,  # type: ignore[arg-type]
        Client(),  # type: ignore[arg-type]
        user_id=1,
        source_id=1,
        supply_id="WB-GI-1",
        shipping_dt="2026-12-26",
    )
    assert out["city"] == "Кинешма"
    assert out["selected_id"] == 20
    assert [item["id"] for item in out["centers"]] == [20, 21]
    assert [item["id"] for item in out["points"]] == [30]
    assert [item["id"] for item in out["items"]] == [20, 21, 30]


def test_order_lookup_uses_assembly_tab() -> None:
    import inspect

    source = inspect.getsource(deliver._supply_order_ids)
    assert "tab = ?" in source
    assert "TAB_ASSEMBLY" in source


def test_city_must_be_cyrillic() -> None:
    try:
        deliver.shipping_points(
            None,  # type: ignore[arg-type]
            supply_id="WB-GI-1",
            city="Moscow",
            office_type="sc",
            shipping_dt="2026-12-26",
            cargo_type=1,
        )
    except ValueError as exc:
        assert "кириллицей" in str(exc)
    else:
        raise AssertionError("latin city must be rejected")
