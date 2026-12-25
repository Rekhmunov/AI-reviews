"""Hand a WB FBS supply to delivery through the Marketplace API."""

from __future__ import annotations

import re
import time
from datetime import date
from typing import Any

from . import wb_fbs
from .repository import ReviewRepository

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_OFFICE_TYPES = ("sc", "sw", "pp", "pfc", "gpp")
_OFFICE_TYPE_SET = frozenset(_OFFICE_TYPES)
_BOX_OFFICE_TYPES = frozenset({"pp", "pfc", "gpp"})
_META_OK = frozenset(
    {
        "filled",
        "optional",
        "sgtinintroduced",
        "sgtin_introduced",
        "introduced",
        "ok",
        "valid",
        "success",
        "passed",
        "approved",
    }
)
_DATE_REQUIRED_CARGO = frozenset({1, 3})
_WAYBILL_FAIL = frozenset({"error", "inconsistentTareType"})


def _first_result(payload: dict[str, Any]) -> dict[str, Any]:
    rows = payload.get("results")
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return rows[0]
    return {}


def _error_text(err: object) -> str:
    if isinstance(err, dict):
        return str(err.get("detail") or err.get("message") or err.get("code") or "").strip()
    return str(err or "").strip()


def _result_error(row: dict[str, Any]) -> str:
    detail = _error_text(row.get("error"))
    if detail:
        return detail
    if row.get("success") is True:
        return ""
    return "WB не подтвердил операцию по поставке"


def _parse_day(value: str) -> str:
    day = str(value or "").strip()
    if not day:
        return ""
    try:
        date.fromisoformat(day)
    except ValueError as exc:
        raise ValueError("Дата отгрузки должна быть в формате ГГГГ-ММ-ДД") from exc
    return day


def _meta_blockers(orders: list[dict[str, Any]]) -> list[str]:
    problems: list[str] = []
    for order in orders:
        order_id = order.get("id") or order.get("orderId") or ""
        details = order.get("metaDetails")
        if not isinstance(details, list):
            continue
        for item in details:
            if not isinstance(item, dict):
                continue
            decision = str(item.get("decision") or "").strip()
            if not decision or decision.lower().replace("-", "_") in _META_OK:
                continue
            key = str(item.get("key") or "маркировка")
            problems.append(f"заказ {order_id}: {key} — {decision}")
    return problems


def shipping_points(
    client: wb_fbs.WbFbsClient,
    *,
    supply_id: str,
    city: str,
    office_type: str,
    shipping_dt: str,
    cargo_type: int,
) -> list[dict[str, Any]]:
    city_name = str(city or "").strip()
    kind = str(office_type or "").strip()
    if not city_name:
        raise ValueError("Укажите город отгрузки")
    if not _CYRILLIC_RE.search(city_name):
        raise ValueError("Город отгрузки укажите кириллицей")
    if kind not in _OFFICE_TYPE_SET:
        raise ValueError("Выберите тип пункта отгрузки")
    day = _parse_day(shipping_dt)
    if int(cargo_type or 0) in _DATE_REQUIRED_CARGO and not day:
        raise ValueError("Для этой поставки укажите дату отгрузки")
    return client.get_shipping_points(
        supply_id,
        city=city_name,
        office_type=kind,
        shipping_dt=day,
    )


def _supply_warehouse_refs(
    repo: ReviewRepository,
    *,
    user_id: int,
    source_id: int,
    supply_id: str,
) -> tuple[int, int]:
    with repo._connect() as conn:
        row = conn.execute(
            repo._sql(
                """
                SELECT warehouse_id, office_id FROM wb_fbs_orders
                WHERE user_id = ? AND source_id = ? AND supply_id = ?
                  AND tab = ?
                  AND (warehouse_id IS NOT NULL OR office_id IS NOT NULL)
                ORDER BY order_id
                LIMIT 1
                """
            ),
            (user_id, source_id, supply_id, wb_fbs.TAB_ASSEMBLY),
        ).fetchone()
    if not row:
        return 0, 0
    data = repo._row_to_dict(row)
    try:
        warehouse_id = int(data.get("warehouse_id") or 0)
    except (TypeError, ValueError):
        warehouse_id = 0
    try:
        office_id = int(data.get("office_id") or 0)
    except (TypeError, ValueError):
        office_id = 0
    return warehouse_id, office_id


def dispatch_city(
    repo: ReviewRepository,
    client: wb_fbs.WbFbsClient,
    *,
    user_id: int,
    source_id: int,
    supply_id: str,
) -> str:
    warehouse_id, office_id = _supply_warehouse_refs(
        repo, user_id=user_id, source_id=source_id, supply_id=supply_id
    )
    offices = client.get_wb_offices()
    if warehouse_id > 0:
        for warehouse in client.get_seller_warehouses():
            try:
                wid = int(warehouse.get("id") or 0)
            except (TypeError, ValueError):
                wid = 0
            if wid != warehouse_id:
                continue
            try:
                office_id = int(warehouse.get("officeId") or office_id or 0)
            except (TypeError, ValueError):
                pass
            break
    if office_id > 0:
        for office in offices:
            try:
                oid = int(office.get("id") or 0)
            except (TypeError, ValueError):
                oid = 0
            if oid != office_id:
                continue
            city = str(office.get("city") or "").strip()
            if city and _CYRILLIC_RE.search(city):
                return city
    raise ValueError("Не удалось определить город склада для списка пунктов отгрузки")


def shipping_points_for_supply(
    repo: ReviewRepository,
    client: wb_fbs.WbFbsClient,
    *,
    user_id: int,
    source_id: int,
    supply_id: str,
    shipping_dt: str,
) -> dict[str, Any]:
    supply = client.get_supply(supply_id)
    city = dispatch_city(
        repo,
        client,
        user_id=user_id,
        source_id=source_id,
        supply_id=supply_id,
    )
    cargo_type = int(supply.get("cargoType") or 0)
    pickup_allowed = supply.get("isPickupPointShipmentAllowed")
    items: list[dict[str, Any]] = []
    seen: set[int] = set()
    errors: list[str] = []
    for index, kind in enumerate(_OFFICE_TYPES):
        if kind == "pp" and pickup_allowed is False:
            continue
        if index:
            time.sleep(0.21)
        try:
            rows = shipping_points(
                client,
                supply_id=supply_id,
                city=city,
                office_type=kind,
                shipping_dt=shipping_dt,
                cargo_type=cargo_type,
            )
        except Exception as exc:
            errors.append(str(exc))
            continue
        for row in rows:
            try:
                point_id = int(row.get("id") or 0)
            except (TypeError, ValueError):
                point_id = 0
            if point_id <= 0 or point_id in seen or row.get("available") is False:
                continue
            seen.add(point_id)
            item = dict(row)
            item["officeType"] = str(row.get("officeType") or kind)
            items.append(item)
    if not items and errors:
        raise RuntimeError(errors[0])
    try:
        selected_id = int(supply.get("shippingPointId") or 0)
    except (TypeError, ValueError):
        selected_id = 0
    try:
        destination_id = int(supply.get("destinationOfficeId") or 0)
    except (TypeError, ValueError):
        destination_id = 0
    centers = [item for item in items if str(item.get("officeType") or "") in {"sc", "sw"}]
    points = [item for item in items if str(item.get("officeType") or "") not in {"sc", "sw"}]
    return {
        "city": city,
        "cargo_type": cargo_type,
        "selected_id": selected_id,
        "destination_office_id": destination_id,
        "centers": centers,
        "points": points,
        "items": items,
    }


def _order_ids(
    repo: ReviewRepository,
    client: wb_fbs.WbFbsClient,
    *,
    user_id: int,
    source_id: int,
    supply_id: str,
) -> list[int]:
    ids = _supply_order_ids(repo, user_id=user_id, source_id=source_id, supply_id=supply_id)
    if ids:
        return ids
    try:
        return [int(x) for x in client.get_supply_order_ids(supply_id) if int(x) > 0]
    except Exception:
        return []


def _local_move(
    repo: ReviewRepository,
    *,
    user_id: int,
    source_id: int,
    supply_id: str,
) -> dict[str, Any]:
    try:
        return wb_fbs.move_supply_to_delivery(
            repo,
            user_id=user_id,
            source_id=source_id,
            supply_id=supply_id,
            deduct_stock=True,
        )
    except Exception as exc:
        raise RuntimeError(
            "WB уже закрыл поставку, но локальный перенос не выполнен. "
            f"Повторите передачу: {exc}"
        ) from exc


def deliver_supply_on_wb(
    repo: ReviewRepository,
    client: wb_fbs.WbFbsClient,
    *,
    user_id: int,
    source_id: int,
    supply_id: str,
    shipping_dt: str,
    shipping_point_id: int,
    shipping_type: str,
    office_type: str,
    waybill_uuid: str = "",
) -> dict[str, Any]:
    sid = str(supply_id or "").strip()
    if not sid:
        raise ValueError("Укажите поставку")
    kind = str(shipping_type or "").strip()
    if kind not in ("selfShipping", "transportCompany"):
        raise ValueError("Выберите способ доставки")
    try:
        point_id = int(shipping_point_id or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("Выберите пункт отгрузки") from exc
    if point_id <= 0:
        raise ValueError("Выберите пункт отгрузки")
    day = _parse_day(shipping_dt)
    supply = client.get_supply(sid)
    if supply.get("done"):
        local = _local_move(repo, user_id=user_id, source_id=source_id, supply_id=sid)
        return {
            "ok": True,
            "supply_id": sid,
            "wb_done": True,
            "waybill_status": "",
            "local": local,
            "message": "Поставка уже передана в доставку на Wildberries",
        }

    cargo_type = int(supply.get("cargoType") or 0)
    if cargo_type in _DATE_REQUIRED_CARGO and not day:
        raise ValueError("Для этой поставки укажите дату отгрузки")
    if str(office_type or "").strip() in _BOX_OFFICE_TYPES:
        if not client.get_supply_boxes(sid):
            raise ValueError("Для отгрузки в ПВЗ сначала создайте грузоместа")

    order_ids = _order_ids(
        repo, client, user_id=user_id, source_id=source_id, supply_id=sid
    )
    if not order_ids:
        raise ValueError("В поставке должен быть хотя бы один заказ")
    blockers = _meta_blockers(client.get_orders_meta(order_ids))
    if blockers:
        raise ValueError("Маркировка не готова: " + "; ".join(blockers[:8]))

    method_item: dict[str, Any] = {
        "supplyId": sid,
        "shippingPointId": point_id,
        "shippingType": kind,
    }
    if day:
        method_item["shippingDt"] = day
    method_row = _first_result(client.set_shipping_method(method_item))
    method_error = _result_error(method_row)
    if method_error:
        raise ValueError(f"Параметры отгрузки: {method_error}")

    waybill_status = ""
    if kind == "transportCompany":
        uid = str(waybill_uuid or "").strip()
        if not _UUID_RE.match(uid):
            raise ValueError("Укажите УИД ТРН из 36 символов")
        waybill_row = _first_result(client.set_supply_waybill(sid, uid))
        waybill_error = _result_error(waybill_row)
        processing = "processing" in waybill_error.lower() or "WaybillUUIDIsProcessing" in waybill_error
        if waybill_error and not processing:
            raise ValueError(f"ЭТрН: {waybill_error}")
        for attempt in range(6):
            status_row = _first_result(client.get_waybill_status(sid))
            status_error = _error_text(status_row.get("error"))
            if status_error:
                raise ValueError(f"Статус ЭТрН: {status_error}")
            waybill_status = str(status_row.get("status") or "").strip()
            if waybill_status == "complete":
                break
            if waybill_status in _WAYBILL_FAIL:
                if waybill_status == "inconsistentTareType":
                    raise ValueError("ЭТрН не принята WB: тип тары не совпадает с грузоместами")
                raise ValueError("ЭТрН не принята WB: ошибка обработки или подписи")
            if attempt < 5:
                time.sleep(2)
        if waybill_status != "complete":
            raise ValueError("ЭТрН ещё обрабатывается. Повторите передачу через минуту")

    client.deliver_supply(sid)
    supply = client.get_supply(sid)
    if not supply.get("done"):
        raise RuntimeError("WB не закрыл поставку после передачи в доставку")

    local = _local_move(repo, user_id=user_id, source_id=source_id, supply_id=sid)
    return {
        "ok": True,
        "supply_id": sid,
        "wb_done": True,
        "waybill_status": waybill_status,
        "local": local,
        "message": "Поставка передана в доставку на Wildberries",
    }


def _supply_order_ids(
    repo: ReviewRepository,
    *,
    user_id: int,
    source_id: int,
    supply_id: str,
) -> list[int]:
    with repo._connect() as conn:
        rows = conn.execute(
            repo._sql(
                """
                SELECT order_id FROM wb_fbs_orders
                WHERE user_id = ? AND source_id = ? AND supply_id = ?
                  AND tab = ?
                """
            ),
            (user_id, source_id, supply_id, wb_fbs.TAB_ASSEMBLY),
        ).fetchall()
    out: list[int] = []
    for row in rows:
        try:
            oid = int(repo._row_to_dict(row).get("order_id") or 0)
        except (TypeError, ValueError):
            oid = 0
        if oid > 0:
            out.append(oid)
    return out
