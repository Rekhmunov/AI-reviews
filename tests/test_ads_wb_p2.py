"""P2 Реклама WB: карточка РК, кластеры/бюджет (read-only), экспорт."""

from __future__ import annotations

from pathlib import Path

from review_processor import ads_wb

ROOT = Path(__file__).resolve().parents[1]
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
WEB_PY = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")
ADS_WB = (ROOT / "review_processor" / "ads_wb.py").read_text(encoding="utf-8")
REPO_PY = (ROOT / "review_processor" / "repository.py").read_text(encoding="utf-8")


def test_cluster_aggregators() -> None:
    v0 = ads_wb._aggregate_v0_cluster_stats(
        [
            {
                "advert_id": 1,
                "nm_id": 10,
                "stats": [
                    {
                        "norm_query": "фраза а",
                        "views": 100,
                        "clicks": 10,
                        "orders": 1,
                        "cpc": 5,
                        "avg_pos": 2.5,
                    }
                ],
            }
        ]
    )
    assert len(v0) == 1
    assert v0[0]["norm_query"] == "фраза а"
    assert v0[0]["spend"] == 50.0

    v1 = ads_wb._aggregate_v1_cluster_stats(
        [
            {
                "advertId": 1,
                "nmId": 10,
                "dailyStats": [
                    {
                        "date": "2026-01-01",
                        "stat": {
                            "normQuery": "фраза б",
                            "views": 50,
                            "clicks": 5,
                            "orders": 2,
                            "spend": 20,
                            "avgPos": 3,
                        },
                    },
                    {
                        "date": "2026-01-02",
                        "stat": {
                            "normQuery": "фраза б",
                            "views": 50,
                            "clicks": 5,
                            "orders": 0,
                            "spend": 10,
                            "avgPos": 5,
                        },
                    },
                ],
            }
        ]
    )
    assert len(v1) == 1
    assert v1[0]["views"] == 100
    assert v1[0]["spend"] == 30.0
    assert v1[0]["avg_pos"] == 4.0


def test_nm_normalize() -> None:
    rows = ads_wb._normalize_nm_rows(
        [
            {
                "nm_id": 111,
                "bids_kopecks": {"search": 1500, "recommendations": 0},
                "subject": {"id": 1, "name": "тест"},
            }
        ]
    )
    assert rows[0]["nm_id"] == 111
    assert rows[0]["bid_search_kopecks"] == 1500
    assert rows[0]["subject_name"] == "тест"


def test_p2_wiring() -> None:
    assert "def get_campaign_detail(" in ADS_WB
    assert "def build_campaigns_export_xlsx(" in ADS_WB
    assert "READ_ONLY_POST_PATHS" in ADS_WB
    assert "/adv/v1/budget/deposit" not in ads_wb.READ_ONLY_POST_PATHS
    assert '@app.get("/api/ads/campaigns/export")' in WEB_PY
    assert '@app.get("/api/ads/campaigns/{advert_id}")' in WEB_PY
    assert "from .ads_wb import" not in REPO_PY
    assert "from .ads_sources import ensure_ads_tables" not in REPO_PY

    assert "openAdsCampaignDetail" in APP_JS
    assert "exportAdsCampaigns" in APP_JS
    assert "/api/ads/campaigns/export" in APP_JS
    assert 'id="adsCampaignDetailModal"' in APP_HTML
    for modal_id in (
        "adsCampaignDetailModal",
        "adsAutopilotModal",
        "adsCampaignStatsModal",
        "adsAutopilotLogModal",
        "adsAlertsModal",
    ):
        marker = f'id="{modal_id}"'
        start = APP_HTML.index(marker)
        tag = APP_HTML[start:APP_HTML.index(">", start)]
        assert "onclick=" not in tag
    assert "Откуда заказы" in APP_HTML
    assert "https://cmp.wildberries.ru/campaigns/edit/" in APP_JS
    assert "data-ads-portal" in APP_JS
    assert 'id="adsCampaignDetailPortal"' in APP_HTML
    assert "Открыть кампанию на портале Wildberries" in APP_JS
    assert "adsDetailOrderZonesTbody" in APP_HTML
    assert 'id="adsAutopilotLogFilterBtn"' in APP_HTML
    assert 'id="adsAutopilotLogDateFrom"' in APP_HTML
    assert 'id="adsAutopilotLogSearch"' in APP_HTML
    assert 'id="adsAutopilotLogSourceFilters"' in APP_HTML
    assert "source_ids" in APP_JS
    assert "function _adsDecisionLogClass(" in APP_JS
    assert "ads-decision-ok" in APP_JS
    assert "ads-decision-err" in APP_JS
    assert "tr.ads-decision-ok td" in (ROOT / "web_static" / "style.css").read_text(encoding="utf-8")
    assert "tr.ads-decision-err td" in (ROOT / "web_static" / "style.css").read_text(encoding="utf-8")
    assert "placement_orders" in APP_JS
    assert "def _campaign_placement_orders(" in ADS_WB
    assert "Excel" in APP_HTML
    assert "Минус-фразы" in APP_HTML
    assert "Показы" in APP_HTML
    assert 'data-sort="views"' in APP_HTML
    assert 'id="adsKpiViews"' in APP_HTML
    assert 'id="adsKpiSumPrice"' in APP_HTML
    assert 'id="adsKpiRoas"' in APP_HTML
    assert 'id="adsKpiCtr"' in APP_HTML
    assert 'id="adsKpiCampaigns"' not in APP_HTML
    assert "adsKpiCampaigns" not in APP_JS
    assert "Сумма заказов" in APP_HTML
    assert ">ROAS<" in APP_HTML
    assert ">CTR<" in APP_HTML
    assert "kpi?.sum_price" in APP_JS
    assert "kpi?.roas" in APP_JS
    assert "kpi?.ctr_pct" in APP_JS
    assert "openAdsCampaignStats" in APP_JS
    assert 'id="adsCampaignStatsModal"' in APP_HTML
    assert "data-ads-stats" in APP_JS
    assert '@app.get("/api/ads/campaigns/{advert_id}/stats")' in WEB_PY
    assert "feedpilot.ads.campaignsPeriod.v1" not in APP_JS
    assert "_adsRestorePeriod" not in APP_JS
    assert "_adsApplyFreshPeriod" in APP_JS
    assert "ADS_FRESH_PERIOD_LAG_DAYS = 1" in APP_JS
    assert "loadAdsCampaignsSection() {\n  _adsApplyFreshPeriod();" in APP_JS
    assert "row.views" in APP_JS
    assert "kpi?.views" in APP_JS
    assert '"views": total_views' in ADS_WB or "views\": total_views" in ADS_WB
