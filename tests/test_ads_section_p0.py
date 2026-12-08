"""P0 Реклама: меню, источники, money-safe defaults (wiring tests)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
WEB_PY = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")
ADS_PY = (ROOT / "review_processor" / "ads_sources.py").read_text(encoding="utf-8")
SCHEMA_SQL = (ROOT / "deploy" / "postgres" / "schema_v1.sql").read_text(encoding="utf-8")
REPO_PY = (ROOT / "review_processor" / "repository.py").read_text(encoding="utf-8")


def test_ads_nav_and_sections_in_html() -> None:
    assert 'id="nav-group-ads-header"' in APP_HTML
    assert "Реклама" in APP_HTML
    assert 'id="nav-ads-campaigns"' in APP_HTML
    assert 'id="nav-ads-sources"' in APP_HTML
    assert 'id="section-ads-campaigns"' in APP_HTML
    assert 'id="section-ads-sources"' in APP_HTML
    assert "Promotion" in APP_HTML
    assert "write_enabled" in APP_HTML or "Запись" in APP_HTML
    assert 'src="/static/app.js?v=' in APP_HTML


def test_ads_js_owner_gates_and_loaders() -> None:
    assert '"ads-campaigns"' in APP_JS
    assert '"ads-sources"' in APP_JS
    assert 'section === "ads-campaigns" || section === "ads-sources"' in APP_JS
    assert "nav-group-ads-header" in APP_JS
    assert "loadAdsCampaignsSection" in APP_JS
    assert "loadAdsSources" in APP_JS
    assert "createAdsSource" in APP_JS
    assert "openEditAdsSourceModal" in APP_JS
    assert "/api/ads/sources" in APP_JS
    assert "/api/ads/campaigns" in APP_JS


def test_ads_api_owner_only_and_no_write_by_default() -> None:
    assert "from . import ads_sources as ads_sources_mod" in WEB_PY
    assert '@app.get("/api/ads/sources")' in WEB_PY
    assert '@app.post("/api/ads/sources")' in WEB_PY
    assert '@app.patch("/api/ads/sources/{source_id}")' in WEB_PY
    assert '@app.post("/api/ads/sources/{source_id}/status")' in WEB_PY
    assert '@app.delete("/api/ads/sources/{source_id}")' in WEB_PY
    assert '@app.get("/api/ads/campaigns")' in WEB_PY
    assert "class AdsSourceCreateRequest" in WEB_PY
    # Owner gate on ads endpoints
    assert WEB_PY.count("_require_tenant_owner(request)") >= 6
    assert '"write_enabled": False' in WEB_PY or "write_enabled=False" in WEB_PY
    assert "include_secrets=False" in WEB_PY
    assert "Preview only" in WEB_PY


def test_ads_sources_module_money_safe() -> None:
    assert "write_enabled BOOLEAN NOT NULL DEFAULT FALSE" in ADS_PY
    assert "write_enabled = FALSE" in ADS_PY
    assert "encrypt_secret" in ADS_PY
    assert "advert-api.wildberries.ru" in ADS_PY
    assert "CREATE TABLE IF NOT EXISTS ads_sources" in ADS_PY
    assert "CREATE TABLE IF NOT EXISTS ads_sources" in SCHEMA_SQL
    # Ads must not participate in shared _migrate_schema (lazy ensure only).
    assert "from .ads_sources import ensure_ads_tables" not in REPO_PY
    assert "uq_ads_sources_active_cabinet" in ADS_PY
    assert "uq_ads_sources_active_cabinet" in SCHEMA_SQL
