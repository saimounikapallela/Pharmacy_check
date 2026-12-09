"""Automated test suite for Pharmacy_check backend, FEFO POS, network & intelligence engine."""

import asyncio
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from datetime import date, timedelta
from html.parser import HTMLParser
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from app import create_app  # noqa: E402
from database.db import get_db  # noqa: E402
from database.seed import seed_database  # noqa: E402
from services import cache as response_cache  # noqa: E402
from services.inventory_service import classify_expiry  # noqa: E402
from services.network_service import execute_redistribution  # noqa: E402


class _FormControlCollector(HTMLParser):
    """Collect form controls and the labels that name them."""

    def __init__(self) -> None:
        super().__init__()
        self.controls: list[dict[str, str]] = []
        self.label_targets: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "label" and values.get("for"):
            self.label_targets.add(values["for"])
        if tag in ("input", "select", "textarea"):
            if values.get("type") == "hidden":
                return
            self.controls.append(values)


class PharmacyCheckTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_pharmacy.db"
        config.DB_PATH = self.db_path
        seed_database(self.db_path, force_reset=True)
        self.app = create_app()

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def request(self, method: str, path: str, *, app=None, **kwargs) -> httpx.Response:
        target = app if app is not None else self.app

        async def _send() -> httpx.Response:
            transport = httpx.ASGITransport(app=target)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                return await client.request(method, path, **kwargs)

        loop = asyncio.SelectorEventLoop()
        try:
            return loop.run_until_complete(_send())
        finally:
            loop.close()

    def test_health_and_frontend_shell(self) -> None:
        res = self.request("GET", "/api/health")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["status"], "ok")
        self.assertIn("currency", body)
        self.assertIn("version", body)
        self.assertIn("thresholds", body)

        page = self.request("GET", "/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Pharmacy_check", page.text)
        for nav_label in (
            "Dashboard",
            "Inventory",
            "Stock In",
            "Stock Out",
            "Barcode Scanner",
            "Expiry Tracking",
            "Network Redistribution",
            "Procurement",
            "Intelligence",
        ):
            self.assertIn(nav_label, page.text)

    def test_expiry_classification_boundaries(self) -> None:
        today = date(2026, 1, 1)
        self.assertEqual(classify_expiry("2025-12-31", today), (-1, "expired"))
        self.assertEqual(classify_expiry("2026-01-01", today), (0, "critical"))
        self.assertEqual(classify_expiry("2026-01-31", today), (30, "critical"))
        self.assertEqual(classify_expiry("2026-02-01", today), (31, "warning"))
        self.assertEqual(classify_expiry("2026-04-01", today), (90, "warning"))
        self.assertEqual(classify_expiry("2026-04-02", today), (91, "safe"))

    def test_barcode_stock_in_and_new_qr_registration(self) -> None:
        # Custom QR format CODE|NAME|RATE|EXPIRY
        exp_date = (date.today() + timedelta(days=200)).isoformat()
        qr_payload = f"8909998887771|Cefixime 200mg|18.50|{exp_date}"

        res = self.request(
            "POST",
            "/api/stock-in",
            json={
                "facility_id": 1,
                "barcode": qr_payload,
                "units": 40,
                "category": "Antibiotic",
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["inventory"]["usable_units"], 40)
        self.assertEqual(body["inventory"]["medicine"]["name"], "Cefixime 200mg")
        self.assertEqual(body["inventory"]["medicine"]["unit_rate"], 18.5)

        lookup = self.request("GET", "/api/barcode/8909998887771?facility_id=1")
        self.assertEqual(lookup.status_code, 200)
        self.assertTrue(lookup.json()["found"])
        self.assertEqual(lookup.json()["usable_units"], 40)

    def test_stock_in_validation_and_expired_batch_warning(self) -> None:
        bad_date = self.request(
            "POST",
            "/api/stock-in",
            json={
                "facility_id": 1,
                "barcode": "8901234560011",
                "units": 5,
                "expiry_date": "31-12-2026",
            },
        )
        self.assertEqual(bad_date.status_code, 400)
        self.assertIn("YYYY-MM-DD", bad_date.json()["detail"])

        unknown_facility = self.request(
            "POST",
            "/api/stock-in",
            json={
                "facility_id": 999,
                "barcode": "8901234560011",
                "units": 5,
                "expiry_date": (date.today() + timedelta(days=30)).isoformat(),
            },
        )
        self.assertEqual(unknown_facility.status_code, 404)

        expired = (date.today() - timedelta(days=2)).isoformat()
        past_batch = self.request(
            "POST",
            "/api/stock-in",
            json={
                "facility_id": 1,
                "barcode": "8901234560011",
                "units": 5,
                "expiry_date": expired,
                "batch_number": "PAST-1",
            },
        )
        self.assertEqual(past_batch.status_code, 200, past_batch.text)
        payload = past_batch.json()
        self.assertEqual(payload["expiry_status"], "expired")
        self.assertTrue(payload["warnings"])
        self.assertGreaterEqual(payload["inventory"]["expired_units"], 5)

    def test_stock_out_fefo_expiry_warning_and_expired_block(self) -> None:
        sell = self.request(
            "POST",
            "/api/stock-out",
            json={"facility_id": 1, "barcode": "8901234560011", "units": 10},
        )
        self.assertEqual(sell.status_code, 200, sell.text)
        data = sell.json()
        self.assertEqual(data["deducted_batches"][0]["batch_number"], "PC-2401")
        self.assertTrue(len(data["expiry_warnings"]) >= 1)
        self.assertEqual(data["inventory"]["usable_units"], 165)

        bad_sell = self.request(
            "POST",
            "/api/stock-out",
            json={"facility_id": 1, "barcode": "8901234560028", "units": 20},
        )
        self.assertEqual(bad_sell.status_code, 400)
        self.assertIn("partner shop", bad_sell.json()["detail"].lower())

    def test_inventory_filters_and_error_contract(self) -> None:
        bad_status = self.request("GET", "/api/inventory?facility_id=1&status=bogus")
        self.assertEqual(bad_status.status_code, 400)
        self.assertIn("detail", bad_status.json())

        missing_facility = self.request("GET", "/api/inventory?facility_id=999")
        self.assertEqual(missing_facility.status_code, 404)

        expired_only = self.request("GET", "/api/inventory?facility_id=1&status=expired")
        self.assertEqual(expired_only.status_code, 200)
        self.assertTrue(all(item["expired_units"] > 0 for item in expired_only.json()["items"]))

        searched = self.request("GET", "/api/inventory?facility_id=1&search=insulin")
        self.assertEqual(searched.status_code, 200)
        self.assertEqual(searched.json()["count"], 1)

    def test_dashboard_kpis_and_chart_invariants(self) -> None:
        res = self.request("GET", "/api/dashboard?facility_id=1")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        kpis = data["kpis"]

        self.assertEqual(kpis["network_facilities"], 4)
        self.assertGreater(kpis["total_usable_units"], 0)
        self.assertGreaterEqual(kpis["surplus_units"], 0)
        self.assertGreater(kpis["value_at_risk"], 0)
        self.assertTrue(0 <= kpis["stock_health_pct"] <= 100)
        self.assertIsNotNone(kpis["next_stockout"])

        charts = data["charts"]
        self.assertEqual(len(charts["expiry_pie"]["values"]), 4)
        self.assertEqual(len(charts["expiry_timeline"]["values"]), 5)
        self.assertEqual(len(charts["consumption_trend"]["values"]), 14)

        # Every batch unit is represented exactly once in the expiry mix.
        self.assertEqual(
            sum(charts["expiry_pie"]["values"]),
            kpis["total_usable_units"] + kpis["expired_units"],
        )
        # The forward timeline excludes expired stock.
        self.assertEqual(sum(charts["expiry_timeline"]["values"]), kpis["total_usable_units"])
        self.assertTrue(data["top_decisions"])

    def test_network_search_and_redistribution_transfer(self) -> None:
        net = self.request("GET", "/api/network/search?query=Amoxicillin&facility_id=1")
        self.assertEqual(net.status_code, 200)
        items = net.json()["items"]
        self.assertEqual(len(items), 1)
        shops = items[0]["shops"]
        self.assertGreaterEqual(len(shops), 4)

        city_shop = next(s for s in shops if "CityHealth" in s["facility_name"])
        before_city = city_shop["usable_units"]

        transfer = self.request(
            "POST",
            "/api/redistribution/execute",
            json={
                "from_facility_id": city_shop["facility_id"],
                "to_facility_id": 1,
                "medicine_id": items[0]["medicine_id"],
                "quantity": 15,
                "reason": "Urgent shortage test",
            },
        )
        self.assertEqual(transfer.status_code, 200, transfer.text)
        self.assertGreater(transfer.json()["average_shelf_life_days"], 0)

        net_after = self.request(
            "GET", "/api/network/search?query=Amoxicillin&facility_id=1"
        ).json()["items"][0]["shops"]
        city_after = next(s for s in net_after if s["facility_id"] == city_shop["facility_id"])
        central_after = next(s for s in net_after if s["facility_id"] == 1)
        self.assertEqual(city_after["usable_units"], before_city - 15)
        self.assertEqual(central_after["usable_units"], 31)

        history = self.request("GET", "/api/redistribution/history").json()["transfers"]
        self.assertTrue(any(t["quantity"] == 15 for t in history))

    def test_network_map_and_facility_health(self) -> None:
        map_res = self.request("GET", "/api/network/map")
        self.assertEqual(map_res.status_code, 200)
        map_data = map_res.json()

        nodes = map_data["nodes"]
        self.assertEqual(len(nodes), 4)
        ids = {node["id"] for node in nodes}
        for node in nodes:
            self.assertIsInstance(node["lat"], (int, float))
            self.assertIsInstance(node["lng"], (int, float))
            self.assertGreaterEqual(node["usable_units"], 0)
            self.assertIn(node["status"], ("healthy", "warning", "critical"))
            self.assertIn("alert_batches", node)

        for flow in map_data["flows"]:
            self.assertIn(flow["from_facility_id"], ids)
            self.assertIn(flow["to_facility_id"], ids)
            self.assertGreater(flow["quantity"], 0)
            self.assertNotEqual(flow["from_facility_id"], flow["to_facility_id"])

        self.assertEqual(map_data["totals"]["facilities"], len(nodes))
        self.assertEqual(
            map_data["totals"]["network_usable_units"], sum(node["usable_units"] for node in nodes)
        )

    def test_redistribution_recommendation_invariants(self) -> None:
        res = self.request("GET", "/api/intelligence/redistribution")
        self.assertEqual(res.status_code, 200)
        items = res.json()["items"]
        self.assertTrue(items)
        for item in items:
            self.assertNotEqual(item["from_facility_id"], item["to_facility_id"])
            self.assertGreater(item["recommended_qty"], 0)
            self.assertIn(item["urgency"], ("Urgent", "Recommended"))
            self.assertIn("reason", item)
        self.assertIn("Urgent", [item["urgency"] for item in items])

    def test_expiry_intelligence_only_flags_at_risk_batches(self) -> None:
        res = self.request("GET", "/api/intelligence/expiry?facility_id=1")
        self.assertEqual(res.status_code, 200)
        items = res.json()["items"]
        self.assertTrue(items)
        self.assertNotIn("safe", {item["expiry_status"] for item in items})
        days = [item["days_to_expiry"] for item in items]
        self.assertEqual(days, sorted(days))
        for item in items:
            self.assertGreaterEqual(item["value_at_risk"], 0)
            self.assertTrue(item["recommended_action"])

    def test_value_at_risk_is_consistent_across_modules(self) -> None:
        dashboard = self.request("GET", "/api/dashboard?facility_id=1").json()
        expiry_items = self.request("GET", "/api/intelligence/expiry?facility_id=1").json()["items"]
        expiry_total = round(sum(item["value_at_risk"] for item in expiry_items), 2)
        self.assertAlmostEqual(dashboard["kpis"]["value_at_risk"], expiry_total, places=1)

        stockout = self.request("GET", "/api/intelligence/stockout?facility_id=1").json()["items"]
        for item in stockout:
            if item["days_remaining"] > 365:
                self.assertIsNone(item["predicted_stockout_date"])

    def test_expiry_actions_require_real_partner_demand(self) -> None:
        items = self.request("GET", "/api/intelligence/expiry?facility_id=1").json()["items"]
        slow_mover = next(
            item
            for item in items
            if item["medicine_name"].startswith("Ginkgo") and item["expiry_status"] == "critical"
        )
        self.assertNotIn("transfer", slow_mover["recommended_action"].lower())
        self.assertIn("clearance", slow_mover["recommended_action"].lower())

        high_demand_surplus = next(
            item for item in items if item["medicine_name"].startswith("Azithromycin")
        )
        self.assertIn("transfer", high_demand_surplus["recommended_action"].lower())

    def test_all_five_intelligence_modules_and_dashboard(self) -> None:
        dash = self.request("GET", "/api/dashboard?facility_id=1")
        self.assertEqual(dash.status_code, 200)

        intel = self.request("GET", "/api/intelligence/summary?facility_id=1")
        self.assertEqual(intel.status_code, 200)
        summary = intel.json()
        self.assertTrue(len(summary["stockout"]) > 0)
        self.assertTrue(len(summary["expiry"]) > 0)
        self.assertTrue(len(summary["redistribution"]) > 0)
        self.assertTrue(len(summary["procurement"]["buy_recommendations"]) > 0)
        self.assertTrue(len(summary["procurement"]["least_bought_advisories"]) > 0)
        self.assertTrue(len(summary["decisions"]) > 0)

        for decision in summary["decisions"]:
            self.assertIn(decision["severity"], ("critical", "warning", "info"))
            self.assertTrue(decision["why"])
            self.assertTrue(decision["recommended_action"])
            self.assertTrue(decision["affected_facilities"])

    def test_procurement_order_persistence_and_validation(self) -> None:
        summary = self.request("GET", "/api/intelligence/summary?facility_id=1").json()
        medicine = summary["procurement"]["buy_recommendations"][0]

        created = self.request(
            "POST",
            "/api/procurement/create",
            json={
                "facility_id": 1,
                "medicine_id": medicine["medicine_id"],
                "suggested_qty": 12,
                "notes": "test order",
            },
        )
        self.assertEqual(created.status_code, 200, created.text)
        order = created.json()["order"]
        self.assertEqual(order["suggested_qty"], 12)
        self.assertGreater(order["estimated_cost"], 0)

        saved = self.request("GET", "/api/intelligence/summary?facility_id=1").json()[
            "procurement_orders"
        ]
        self.assertEqual(saved[0]["id"], order["id"])

        missing_medicine = self.request(
            "POST",
            "/api/procurement/create",
            json={"facility_id": 1, "medicine_id": 9999, "suggested_qty": 5},
        )
        self.assertEqual(missing_medicine.status_code, 404)

        too_large = self.request(
            "POST",
            "/api/procurement/create",
            json={"facility_id": 1, "medicine_id": 1, "suggested_qty": 0},
        )
        self.assertEqual(too_large.status_code, 422)

    def test_facility_duplicate_is_rejected(self) -> None:
        duplicate = self.request(
            "POST",
            "/api/facilities",
            json={
                "name": "CityHealth Medical Store",
                "location": "Another road",
                "distance_km": 3.0,
                "transport_hours": 0.4,
            },
        )
        self.assertEqual(duplicate.status_code, 400)
        self.assertIn("already exists", duplicate.json()["detail"])

        created = self.request(
            "POST",
            "/api/facilities",
            json={
                "name": "Lakeview Chemist",
                "location": "Lake road",
                "distance_km": 6.0,
                "transport_hours": 0.8,
            },
        )
        self.assertEqual(created.status_code, 200, created.text)
        facility = created.json()["facility"]
        self.assertTrue(facility["lat"] is not None and facility["lng"] is not None)

    def test_demo_reset_restarts_primary_facility_id(self) -> None:
        created = self.request(
            "POST",
            "/api/facilities",
            json={
                "name": "Extra Store",
                "location": "Test lane",
                "distance_km": 2.0,
                "transport_hours": 0.3,
            },
        )
        self.assertEqual(created.status_code, 200)
        self.assertGreater(created.json()["facility"]["id"], 4)

        reset = self.request("POST", "/api/demo/reset")
        self.assertEqual(reset.status_code, 200)

        facilities = self.request("GET", "/api/facilities").json()["facilities"]
        self.assertEqual(sorted(f["id"] for f in facilities), [1, 2, 3, 4])
        # Regression: the old seed left AUTOINCREMENT offsets, so facility 1 disappeared.
        dashboard = self.request("GET", "/api/dashboard?facility_id=1")
        self.assertEqual(dashboard.status_code, 200)

    def test_stock_in_does_not_silently_reprice_catalogue(self) -> None:
        """A delivery at a different rate keeps the batch price but not the catalogue."""
        with get_db() as conn:
            before = conn.execute(
                "SELECT unit_rate FROM medicines WHERE barcode = ?", ("8901234560011",)
            ).fetchone()[0]

        res = self.request(
            "POST",
            "/api/stock-in",
            json={
                "facility_id": 1,
                "barcode": "8901234560011",
                "units": 3,
                "rate": 99.99,
                "expiry_date": (date.today() + timedelta(days=400)).isoformat(),
                "batch_number": "RATE-1",
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertTrue(any("catalogue rate" in w for w in res.json()["warnings"]))

        with get_db() as conn:
            after = conn.execute(
                "SELECT unit_rate FROM medicines WHERE barcode = ?", ("8901234560011",)
            ).fetchone()[0]
            batch_rate = conn.execute(
                "SELECT purchase_rate FROM batches WHERE batch_number = 'RATE-1'"
            ).fetchone()[0]
        self.assertEqual(before, after, "catalogue rate must not change on stock-in")
        self.assertAlmostEqual(batch_rate, 99.99, places=2)

        opted_in = self.request(
            "POST",
            "/api/stock-in",
            json={
                "facility_id": 1,
                "barcode": "8901234560011",
                "units": 1,
                "rate": 3.25,
                "update_catalogue_rate": True,
                "expiry_date": (date.today() + timedelta(days=400)).isoformat(),
                "batch_number": "RATE-2",
            },
        )
        self.assertEqual(opted_in.status_code, 200, opted_in.text)
        with get_db() as conn:
            explicit = conn.execute(
                "SELECT unit_rate FROM medicines WHERE barcode = ?", ("8901234560011",)
            ).fetchone()[0]
        self.assertAlmostEqual(explicit, 3.25, places=2)

    def test_inventory_filters_match_displayed_status(self) -> None:
        """Every row inside a filter carries a badge that belongs to that filter."""
        expiring = self.request("GET", "/api/inventory?facility_id=1&status=expiring_soon").json()[
            "items"
        ]
        self.assertTrue(expiring)
        for item in expiring:
            self.assertIn(item["overall_status"], ("expiring_soon", "warning"), item["name"])

        low = self.request("GET", "/api/inventory?facility_id=1&status=low_stock").json()["items"]
        self.assertTrue(low)
        for item in low:
            self.assertEqual(item["overall_status"], "low_stock", item["name"])

    def test_network_search_escapes_like_wildcards(self) -> None:
        """User input cannot act as a SQL LIKE wildcard."""
        wildcard = self.request("GET", "/api/network/search?query=%25&facility_id=1")
        self.assertEqual(wildcard.status_code, 200)
        self.assertEqual(wildcard.json()["count"], 0)

        underscore = self.request("GET", "/api/network/search?query=_&facility_id=1")
        self.assertEqual(underscore.status_code, 200)
        self.assertEqual(underscore.json()["count"], 0)

        real = self.request("GET", "/api/network/search?query=Para&facility_id=1")
        self.assertEqual(real.json()["count"], 1)

    def test_health_reports_degraded_when_database_is_unreadable(self) -> None:
        broken = Path(self.tmp_dir.name) / "not-a-db.db"
        broken.write_bytes(b"this is not a sqlite database")
        original = config.DB_PATH
        config.DB_PATH = broken
        try:
            res = self.request("GET", "/api/health")
        finally:
            config.DB_PATH = original
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.json()["status"], "degraded")

    def test_security_headers_docs_gating_and_cross_site_writes(self) -> None:
        ok = self.request("GET", "/api/health")
        self.assertEqual(ok.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(ok.headers.get("referrer-policy"), "strict-origin-when-cross-origin")
        self.assertIn("frame-ancestors 'none'", ok.headers.get("content-security-policy", ""))
        self.assertEqual(ok.headers.get("cache-control"), "no-store")

        # API docs stay off unless PHARMACY_ENABLE_DOCS is set for a deployment.
        self.assertEqual(self.request("GET", "/docs").status_code, 404)
        self.assertEqual(self.request("GET", "/openapi.json").status_code, 404)

        cross_site = self.request(
            "POST",
            "/api/stock-in",
            json={
                "facility_id": 1,
                "barcode": "8901234560011",
                "units": 1,
                "expiry_date": (date.today() + timedelta(days=60)).isoformat(),
            },
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(cross_site.status_code, 403)
        self.assertIn("Cross-site", cross_site.json()["detail"])

    def test_same_origin_browser_writes_survive_a_host_rewriting_proxy(self) -> None:
        """Sec-Fetch-Site: same-origin is accepted when a proxy rewrites Host."""
        payload = {
            "facility_id": 1,
            "barcode": "8901234560011",
            "units": 1,
            "expiry_date": (date.today() + timedelta(days=60)).isoformat(),
        }
        allowed = self.request(
            "POST",
            "/api/stock-in",
            json=payload,
            headers={
                "Origin": "https://public.example",
                "Sec-Fetch-Site": "same-origin",
            },
        )
        self.assertEqual(allowed.status_code, 200, allowed.text)

        cross_site = self.request(
            "POST",
            "/api/stock-in",
            json=payload,
            headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(cross_site.status_code, 403)

        mismatched = self.request(
            "POST",
            "/api/stock-in",
            json=payload,
            headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "same-site"},
        )
        self.assertEqual(mismatched.status_code, 403)

    def test_transfer_validation_leaves_stock_untouched(self) -> None:
        with get_db() as conn:
            med_id = conn.execute(
                "SELECT id FROM medicines WHERE name = 'Paracetamol 650mg'"
            ).fetchone()[0]
            before = conn.execute(
                "SELECT COALESCE(SUM(quantity), 0) FROM batches "
                "WHERE facility_id = 2 AND medicine_id = ?",
                (med_id,),
            ).fetchone()[0]

        unknown = self.request(
            "POST",
            "/api/redistribution/execute",
            json={
                "from_facility_id": 999,
                "to_facility_id": 1,
                "medicine_id": med_id,
                "quantity": 1,
            },
        )
        self.assertEqual(unknown.status_code, 404)

        same = self.request(
            "POST",
            "/api/redistribution/execute",
            json={"from_facility_id": 2, "to_facility_id": 2, "medicine_id": med_id, "quantity": 1},
        )
        self.assertEqual(same.status_code, 400)

        too_many = self.request(
            "POST",
            "/api/redistribution/execute",
            json={
                "from_facility_id": 2,
                "to_facility_id": 1,
                "medicine_id": med_id,
                "quantity": before + 50,
            },
        )
        self.assertEqual(too_many.status_code, 400)

        with get_db() as conn:
            after = conn.execute(
                "SELECT COALESCE(SUM(quantity), 0) FROM batches "
                "WHERE facility_id = 2 AND medicine_id = ?",
                (med_id,),
            ).fetchone()[0]
            orders = conn.execute(
                "SELECT COUNT(*) FROM redistribution_orders WHERE medicine_id = ?", (med_id,)
            ).fetchone()[0]
        self.assertEqual(before, after, "rejected transfers must not move stock")
        self.assertEqual(orders, 0)

    def test_concurrent_transfers_cannot_over_withdraw(self) -> None:
        """Two simultaneous transfers of the same surplus never exceed it."""
        with get_db() as conn:
            med_id = conn.execute(
                "SELECT id FROM medicines WHERE name = 'Paracetamol 650mg'"
            ).fetchone()[0]
            available = conn.execute(
                """
                SELECT COALESCE(SUM(quantity), 0) FROM batches
                WHERE facility_id = 2 AND medicine_id = ? AND quantity > 0 AND expiry_date >= ?
                """,
                (med_id, date.today().isoformat()),
            ).fetchone()[0]
        self.assertGreater(available, 0)

        outcomes: list[str] = []

        def attempt(tag: int) -> None:
            try:
                with get_db(immediate=True) as conn:
                    execute_redistribution(
                        conn,
                        from_facility_id=2,
                        to_facility_id=1,
                        medicine_id=med_id,
                        quantity=available,
                        reason=f"concurrency test {tag}",
                    )
                outcomes.append("ok")
            except (ValueError, sqlite3.Error):
                outcomes.append("rejected")

        threads = [threading.Thread(target=attempt, args=(index,)) for index in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)

        with get_db() as conn:
            moved = conn.execute(
                "SELECT COALESCE(SUM(quantity), 0) FROM redistribution_orders "
                "WHERE medicine_id = ?",
                (med_id,),
            ).fetchone()[0]
            negatives = conn.execute("SELECT COUNT(*) FROM batches WHERE quantity < 0").fetchone()[
                0
            ]
        self.assertLessEqual(moved, available, "transfers must not exceed the surplus")
        self.assertEqual(negatives, 0)
        self.assertEqual(outcomes.count("ok"), 1)

    def test_stock_out_stock_alert_payloads(self) -> None:
        """Dispensing returns OUT OF STOCK and LOW STOCK alerts with real counts."""
        sold_out = self.request(
            "POST",
            "/api/stock-out",
            json={"facility_id": 1, "barcode": "8901234560042", "units": 4},
        )
        self.assertEqual(sold_out.status_code, 200, sold_out.text)
        body = sold_out.json()
        self.assertEqual(body["inventory"]["usable_units"], 0)
        alert = body["stock_alert"]
        self.assertIsNotNone(alert)
        self.assertEqual(alert["status"], "out_of_stock")
        self.assertEqual(alert["level"], "critical")
        self.assertEqual(alert["title"], "OUT OF STOCK")
        self.assertEqual(alert["usable_units"], 0)
        self.assertIn("OUT OF STOCK", body["low_stock_alert"])

        lookup = self.request("GET", "/api/barcode/8901234560042?facility_id=1")
        self.assertEqual(lookup.status_code, 200)
        self.assertEqual(lookup.json()["stock_alert"]["status"], "out_of_stock")

        low = self.request(
            "POST",
            "/api/stock-out",
            json={"facility_id": 1, "barcode": "8901234560011", "units": 96},
        )
        self.assertEqual(low.status_code, 200, low.text)
        low_body = low.json()
        self.assertEqual(low_body["inventory"]["usable_units"], 79)
        low_alert = low_body["stock_alert"]
        self.assertEqual(low_alert["status"], "low_stock")
        self.assertEqual(low_alert["level"], "warning")
        self.assertEqual(low_alert["title"], "LOW STOCK WARNING")
        self.assertEqual(low_alert["min_stock_level"], 80)
        self.assertIn("79", low_alert["message"])

        healthy = self.request("GET", "/api/barcode/8901234560080?facility_id=1")
        self.assertIsNone(healthy.json()["stock_alert"])

    def test_pagination_parameters_on_inventory_and_stockout(self) -> None:
        """Inventory and stockout endpoints honour limit/offset and report totals."""
        full = self.request("GET", "/api/inventory?facility_id=1").json()
        total = full["count"]
        self.assertGreater(total, 3)
        self.assertEqual(full["total"], total)
        self.assertEqual(full["limit"], config.DEFAULT_PAGE_SIZE)
        self.assertFalse(full["has_more"])

        page = self.request("GET", "/api/inventory?facility_id=1&limit=3&offset=2").json()
        self.assertEqual(len(page["items"]), 3)
        self.assertEqual(page["count"], 3)
        self.assertEqual(page["total"], total)
        self.assertEqual(page["offset"], 2)
        self.assertEqual(page["limit"], 3)
        self.assertTrue(page["has_more"])
        self.assertEqual(page["items"], full["items"][2:5])

        tail = self.request(
            "GET", f"/api/inventory?facility_id=1&limit=3&offset={total - 1}"
        ).json()
        self.assertEqual(len(tail["items"]), 1)
        self.assertFalse(tail["has_more"])

        for bad in ("limit=0", "limit=501", "offset=-1"):
            self.assertEqual(
                self.request("GET", f"/api/inventory?facility_id=1&{bad}").status_code,
                422,
                bad,
            )

        stockout_full = self.request("GET", "/api/intelligence/stockout?facility_id=1").json()
        stockout_total = stockout_full["total"]
        self.assertGreater(stockout_total, 2)
        self.assertEqual(stockout_full["limit"], config.DEFAULT_PAGE_SIZE)
        stockout_page = self.request(
            "GET", "/api/intelligence/stockout?facility_id=1&limit=2&offset=1"
        ).json()
        self.assertEqual(len(stockout_page["items"]), 2)
        self.assertEqual(stockout_page["total"], stockout_total)
        self.assertEqual(stockout_page["offset"], 1)
        self.assertTrue(stockout_page["has_more"])
        self.assertEqual(stockout_page["items"], stockout_full["items"][1:3])

    def test_html_accessibility_contract(self) -> None:
        """The served page exposes alert, live-region, label and SVG semantics."""
        page = self.request("GET", "/")
        self.assertEqual(page.status_code, 200)
        html = page.text

        self.assertRegex(
            html,
            r'<div id="dispensing-alert"[^>]*role="alert"[^>]*aria-live="assertive"',
        )
        self.assertGreaterEqual(html.count('aria-live="polite"'), 8)
        self.assertGreaterEqual(html.count('role="img"'), 9)
        self.assertIn('aria-label="Facility network stock health map"', html)
        self.assertIn('aria-label="14-day consumption trend"', html)

        collector = _FormControlCollector()
        collector.feed(html)
        self.assertGreater(len(collector.controls), 10)
        for control in collector.controls:
            name = control.get("id", "") or control.get("name", "")
            self.assertTrue(
                control.get("aria-label")
                or control.get("aria-labelledby")
                or name in collector.label_targets,
                f"Form control without an accessible name: {control}",
            )

    def test_admin_token_protection(self) -> None:
        """PHARMACY_ADMIN_TOKEN guards the destructive demo reset."""
        original = config.ADMIN_TOKEN
        config.ADMIN_TOKEN = "test-admin-token"
        try:
            denied = self.request("POST", "/api/demo/reset")
            self.assertEqual(denied.status_code, 403)
            self.assertIn("admin token", denied.json()["detail"].lower())

            wrong = self.request(
                "POST", "/api/demo/reset", headers={"X-Admin-Token": "wrong-token"}
            )
            self.assertEqual(wrong.status_code, 403)

            allowed = self.request(
                "POST", "/api/demo/reset", headers={"X-Admin-Token": "test-admin-token"}
            )
            self.assertEqual(allowed.status_code, 200, allowed.text)
            self.assertEqual(allowed.json()["status"], "ok")
        finally:
            config.ADMIN_TOKEN = original

    def test_admin_token_guards_every_mutating_endpoint(self) -> None:
        """Stock, transfer and procurement writes need X-Admin-Token when configured."""
        with get_db() as conn:
            med_id = conn.execute(
                "SELECT id FROM medicines WHERE name = 'Paracetamol 650mg'"
            ).fetchone()[0]
        original = config.ADMIN_TOKEN
        config.ADMIN_TOKEN = "mutate-token"
        today = date.today() + timedelta(days=120)
        calls = [
            (
                "/api/stock-in",
                {
                    "facility_id": 1,
                    "barcode": "8901234560011",
                    "units": 1,
                    "expiry_date": today.isoformat(),
                    "batch_number": "TOKEN-1",
                },
            ),
            ("/api/stock-out", {"facility_id": 1, "barcode": "8901234560011", "units": 1}),
            (
                "/api/redistribution/execute",
                {
                    "from_facility_id": 2,
                    "to_facility_id": 1,
                    "medicine_id": med_id,
                    "quantity": 1,
                },
            ),
            (
                "/api/procurement/create",
                {"facility_id": 1, "medicine_id": med_id, "suggested_qty": 1},
            ),
        ]
        try:
            for path, payload in calls:
                denied = self.request("POST", path, json=payload)
                self.assertEqual(denied.status_code, 403, path)
                self.assertIn("admin token", denied.json()["detail"].lower())
                allowed = self.request(
                    "POST", path, json=payload, headers={"X-Admin-Token": "mutate-token"}
                )
                self.assertEqual(allowed.status_code, 200, f"{path}: {allowed.text}")

            # Facility registration is a write too: it needs the same token.
            facility_payload = {"name": "Token Guarded Store", "location": "Guard lane"}
            denied_facility = self.request("POST", "/api/facilities", json=facility_payload)
            self.assertEqual(denied_facility.status_code, 403)
            allowed_facility = self.request(
                "POST",
                "/api/facilities",
                json=facility_payload,
                headers={"X-Admin-Token": "mutate-token"},
            )
            self.assertEqual(allowed_facility.status_code, 200, allowed_facility.text)
        finally:
            config.ADMIN_TOKEN = original

        # With the token unset, the public demo stays fully interactive.
        self.assertIsNone(config.ADMIN_TOKEN)
        self.assertEqual(
            self.request(
                "POST",
                "/api/facilities",
                json={"name": "Open Registration Store", "location": "Open lane"},
            ).status_code,
            200,
        )

    def test_frontend_loads_only_local_assets(self) -> None:
        """The page has no CDN, font host or other third-party asset URL."""
        page = self.request("GET", "/").text
        for external in ("cdn.jsdelivr.net", "fonts.googleapis.com", "fonts.gstatic.com"):
            self.assertNotIn(external, page)
        self.assertNotRegex(page, r'(?:src|href)="https?://')
        self.assertIn('type="module" src="/static/js/app.js', page)
        for asset in (
            "static/vendor/html5-qrcode.min.js",
            "static/vendor/chart.umd.min.js",
            "static/js/modules/alerts.js",
            "static/js/modules/inventory.js",
            "static/js/modules/network.js",
            "static/js/modules/intelligence.js",
        ):
            path = ROOT / asset
            self.assertTrue(path.is_file(), asset)
            self.assertGreater(path.stat().st_size, 500, asset)

    def test_requirements_are_exactly_pinned(self) -> None:
        """No dependency may float on an open-ended lower bound."""
        lines = [
            line.strip()
            for line in (ROOT / "requirements.txt").read_text().splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertTrue(lines)
        for line in lines:
            self.assertRegex(line, r"^[A-Za-z0-9_.\-]+==\d+(\.\d+)+$", line)

    def test_write_rate_limit_returns_429(self) -> None:
        original = config.RATE_LIMIT_WRITE_PER_MINUTE
        config.RATE_LIMIT_WRITE_PER_MINUTE = 2
        headers = {"X-Forwarded-For": "203.0.113.77"}
        payload = {
            "facility_id": 1,
            "barcode": "8901234560011",
            "units": 1,
            "expiry_date": (date.today() + timedelta(days=90)).isoformat(),
        }
        try:
            codes = [
                self.request("POST", "/api/stock-in", json=payload, headers=headers).status_code
                for _ in range(3)
            ]
        finally:
            config.RATE_LIMIT_WRITE_PER_MINUTE = original
        self.assertEqual(codes[:2], [200, 200])
        self.assertEqual(codes[2], 429)

    def test_gzip_compression_and_static_cache_headers(self) -> None:
        """Large responses are gzipped and each asset group has a cache policy."""
        page = self.request("GET", "/", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(page.status_code, 200)
        self.assertIn("gzip", page.headers.get("content-encoding", ""))
        self.assertLess(int(page.headers["content-length"]), len(page.text.encode()))

        vendor = self.request("GET", "/static/vendor/chart.umd.min.js")
        self.assertEqual(vendor.headers["cache-control"], "public, max-age=31536000, immutable")
        self.assertIn("gzip", vendor.headers.get("content-encoding", ""))

        css = self.request("GET", "/static/css/styles.css")
        self.assertEqual(css.status_code, 200)
        self.assertEqual(css.headers["cache-control"], "public, max-age=86400")

        api = self.request("GET", "/api/health")
        self.assertEqual(api.headers["cache-control"], "no-store")

    def test_analytics_cache_invalidates_after_fefo_writes(self) -> None:
        """Dashboard and summary are cached, then dropped by stock-in and stock-out."""
        response_cache.clear()
        first = self.request("GET", "/api/dashboard?facility_id=1").json()
        units = first["kpis"]["total_usable_units"]
        again = self.request("GET", "/api/dashboard?facility_id=1").json()
        self.assertEqual(again["kpis"]["total_usable_units"], units)
        self.assertGreaterEqual(response_cache.stats()["hits"], 1)
        self.assertEqual(
            self.request("GET", "/api/intelligence/summary?facility_id=1").status_code, 200
        )

        expiry = (date.today() + timedelta(days=200)).isoformat()
        stock_in = self.request(
            "POST",
            "/api/stock-in",
            json={"facility_id": 1, "barcode": "8901234560011", "units": 5, "expiry_date": expiry},
        )
        self.assertEqual(stock_in.status_code, 200, stock_in.text)
        self.assertEqual(response_cache.stats()["entries"], 0)
        after_in = self.request("GET", "/api/dashboard?facility_id=1").json()
        self.assertEqual(after_in["kpis"]["total_usable_units"], units + 5)

        stock_out = self.request(
            "POST",
            "/api/stock-out",
            json={
                "facility_id": 1,
                "barcode": "8901234560011",
                "units": 2,
                "notes": "Cache invalidation check",
            },
        )
        self.assertEqual(stock_out.status_code, 200, stock_out.text)
        after_out = self.request("GET", "/api/dashboard?facility_id=1").json()
        self.assertEqual(after_out["kpis"]["total_usable_units"], units + 3)

    def test_ttl_cache_expires_and_clears(self) -> None:
        """The cache honours its TTL and can be cleared on demand."""
        response_cache.clear()
        response_cache.set("probe", {"value": 1}, ttl=60)
        self.assertEqual(response_cache.get("probe"), {"value": 1})
        response_cache.set("stale", "x", ttl=-1)
        self.assertIsNone(response_cache.get("stale"))
        response_cache.clear()
        self.assertIsNone(response_cache.get("probe"))

    def test_scanner_library_and_search_debounce(self) -> None:
        """The camera library is lazy-loaded and search input is debounced."""
        page = self.request("GET", "/").text
        self.assertNotIn("html5-qrcode.min.js?v=", page)
        self.assertIn("lazy-loaded by scanner.js", page)

        scanner = (ROOT / "static/js/scanner.js").read_text()
        self.assertIn("loadQrLibrary", scanner)
        self.assertIn("script.src = QR_LIBRARY_URL", scanner)

        inventory = (ROOT / "static/js/modules/inventory.js").read_text()
        self.assertIn("debounce(() => loadInventory(), 200)", inventory)
        self.assertIn("renderRows(tbody", inventory)

    def test_facility_registration_rejects_bad_token_and_audit_logs(self) -> None:
        """A missing or invalid token on POST /api/facilities returns 403 and logs."""
        payload = {"name": "Audit Guarded Store", "location": "Audit lane"}
        original = config.ADMIN_TOKEN
        config.ADMIN_TOKEN = "audit-token"
        try:
            with self.assertLogs("pharmacy_check.audit", level="WARNING") as captured:
                missing = self.request("POST", "/api/facilities", json=payload)
            self.assertEqual(missing.status_code, 403)
            self.assertIn("admin token", missing.json()["detail"].lower())
            log_text = "\n".join(captured.output)
            self.assertIn("admin_token_rejected", log_text)
            self.assertIn("ip=", log_text)
            self.assertNotIn("audit-token", log_text)

            invalid = self.request(
                "POST", "/api/facilities", json=payload, headers={"X-Admin-Token": "wrong"}
            )
            self.assertEqual(invalid.status_code, 403)

            names = [f["name"] for f in self.request("GET", "/api/facilities").json()["facilities"]]
            self.assertNotIn("Audit Guarded Store", names)
        finally:
            config.ADMIN_TOKEN = original

    def test_session_login_sets_httponly_cookie_and_authorises_writes(self) -> None:
        """POST /api/auth/session issues a strict HttpOnly cookie, not the token."""
        original = config.ADMIN_TOKEN
        try:
            open_state = self.request("POST", "/api/auth/session", json={"token": ""})
            self.assertEqual(open_state.status_code, 200)
            self.assertFalse(open_state.json()["auth_required"])
            self.assertNotIn("set-cookie", open_state.headers)

            config.ADMIN_TOKEN = "session-token"
            self.assertEqual(
                self.request("POST", "/api/auth/session", json={"token": "wrong"}).status_code,
                403,
            )

            login = self.request("POST", "/api/auth/session", json={"token": "session-token"})
            self.assertEqual(login.status_code, 200, login.text)
            self.assertTrue(login.json()["auth_required"])
            cookie_header = login.headers["set-cookie"]
            lowered = cookie_header.lower()
            self.assertIn("httponly", lowered)
            self.assertIn("samesite=strict", lowered)
            self.assertIn("path=/", lowered)
            self.assertNotIn("session-token", cookie_header)

            cookie_pair = cookie_header.split(";", 1)[0]
            cookie_name, cookie_value = cookie_pair.split("=", 1)
            self.assertEqual(cookie_name, config.SESSION_COOKIE_NAME)

            allowed = self.request(
                "POST",
                "/api/facilities",
                json={"name": "Session Store", "location": "Cookie lane"},
                headers={"Cookie": cookie_pair},
            )
            self.assertEqual(allowed.status_code, 200, allowed.text)

            # The cookie digest is not the admin token and cannot act as a header.
            self.assertEqual(
                self.request(
                    "POST",
                    "/api/facilities",
                    json={"name": "Digest Header Store", "location": "Digest lane"},
                    headers={"X-Admin-Token": cookie_value},
                ).status_code,
                403,
            )
        finally:
            config.ADMIN_TOKEN = original

    def test_admin_token_comparison_is_timing_safe(self) -> None:
        """Token checks go through secrets.compare_digest, never a plain ==."""
        from unittest import mock

        import routes.common as common

        original = config.ADMIN_TOKEN
        config.ADMIN_TOKEN = "constant-time-token"
        try:
            with mock.patch.object(common.secrets, "compare_digest", return_value=False) as spy:
                res = self.request(
                    "POST",
                    "/api/facilities",
                    json={"name": "Timing Store", "location": "Time lane"},
                    headers={"X-Admin-Token": "constant-time-token"},
                )
            self.assertEqual(res.status_code, 403)
            self.assertGreaterEqual(spy.call_count, 1)
            candidate, expected = spy.call_args.args
            self.assertEqual(candidate, b"constant-time-token")
            self.assertEqual(expected, b"constant-time-token")
        finally:
            config.ADMIN_TOKEN = original

    def test_barcode_and_batch_number_character_validation(self) -> None:
        """Unsafe barcode and batch characters are rejected with 422."""
        expiry = (date.today() + timedelta(days=90)).isoformat()
        for bad in ("8901234560011<script>", "8901234 560011", "8901234560011;DROP"):
            res = self.request(
                "POST",
                "/api/stock-in",
                json={"facility_id": 1, "barcode": bad, "units": 1, "expiry_date": expiry},
            )
            self.assertEqual(res.status_code, 422, bad)

        bad_batch = self.request(
            "POST",
            "/api/stock-in",
            json={
                "facility_id": 1,
                "barcode": "8901234560011",
                "units": 1,
                "expiry_date": expiry,
                "batch_number": "BAD BATCH<>",
            },
        )
        self.assertEqual(bad_batch.status_code, 422)

        # Control characters are stripped, not fatal, so a scanner glitch still works.
        cleaned = self.request(
            "POST",
            "/api/stock-out",
            json={"facility_id": 1, "barcode": "890\u00001234560011", "units": 1},
        )
        self.assertEqual(cleaned.status_code, 200, cleaned.text)

        # The pipe-delimited QR payload still works: only the code part is strict.
        qr = self.request(
            "POST",
            "/api/stock-in",
            json={
                "facility_id": 1,
                "barcode": f"8900000000017|Test Tablet 10mg|12.00|{expiry}",
                "units": 2,
            },
        )
        self.assertEqual(qr.status_code, 200, qr.text)

    def test_content_security_policy_and_trusted_hosts(self) -> None:
        """CSP locks the page down and TrustedHost rejects an unknown host."""
        headers = self.request("GET", "/").headers
        csp = headers["content-security-policy"]
        for directive in (
            "frame-ancestors 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            "object-src 'none'",
            "default-src 'self'",
        ):
            self.assertIn(directive, csp)
        self.assertEqual(headers["x-frame-options"], "DENY")

        original = config.ALLOWED_HOSTS
        self.assertEqual(config.ALLOWED_HOSTS, ["*"])
        config.ALLOWED_HOSTS = ["pharmacy.example"]
        try:
            guarded = create_app()
            blocked = self.request(
                "GET", "/api/health", app=guarded, headers={"Host": "evil.example"}
            )
            self.assertEqual(blocked.status_code, 400)
            allowed = self.request(
                "GET", "/api/health", app=guarded, headers={"Host": "pharmacy.example"}
            )
            self.assertEqual(allowed.status_code, 200)
        finally:
            config.ALLOWED_HOSTS = original

    def test_allowed_hosts_accepts_leading_dot_entry(self) -> None:
        """A leading-dot ALLOWED_HOSTS entry accepts any subdomain of that domain."""
        original_env = os.environ.get("ALLOWED_HOSTS")
        original_hosts = config.ALLOWED_HOSTS
        os.environ["ALLOWED_HOSTS"] = ".example.com,localhost"
        try:
            hosts = config._allowed_hosts()
            self.assertEqual(hosts, ["*.example.com", "localhost"])
            config.ALLOWED_HOSTS = hosts
            guarded = create_app()
            allowed = self.request(
                "GET", "/api/health", app=guarded, headers={"Host": "shop.example.com"}
            )
            self.assertEqual(allowed.status_code, 200)
        finally:
            config.ALLOWED_HOSTS = original_hosts
            if original_env is None:
                os.environ.pop("ALLOWED_HOSTS", None)
            else:
                os.environ["ALLOWED_HOSTS"] = original_env

    def test_audit_log_records_security_events(self) -> None:
        """Resets, facility registrations and transfers leave an audit trail."""
        with get_db() as conn:
            med_id = conn.execute(
                "SELECT id FROM medicines WHERE name = 'Paracetamol 650mg'"
            ).fetchone()[0]

        with self.assertLogs("pharmacy_check.audit", level="INFO") as captured:
            reset = self.request("POST", "/api/demo/reset")
            created = self.request(
                "POST",
                "/api/facilities",
                json={"name": "Audit Trail Store", "location": "Log lane"},
            )
            transfer = self.request(
                "POST",
                "/api/redistribution/execute",
                json={
                    "from_facility_id": 2,
                    "to_facility_id": 1,
                    "medicine_id": med_id,
                    "quantity": 2,
                },
            )

        self.assertEqual(reset.status_code, 200)
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(transfer.status_code, 200, transfer.text)
        log_text = "\n".join(captured.output)
        for event in ("demo_reset", "facility_registered", "stock_transfer"):
            self.assertIn(event, log_text)


if __name__ == "__main__":
    unittest.main()
