"""Automated test suite for Pharmacy_check backend, FEFO POS, network & intelligence engine."""

import asyncio
from datetime import date, timedelta
from pathlib import Path
import sys
import tempfile
import unittest

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from app import create_app  # noqa: E402
from database.seed import seed_database  # noqa: E402


class PharmacyCheckTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_pharmacy.db"
        config.DB_PATH = self.db_path
        seed_database(self.db_path, force_reset=True)
        self.app = create_app()

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        async def _send() -> httpx.Response:
            transport = httpx.ASGITransport(app=self.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                return await client.request(method, path, **kwargs)

        loop = asyncio.SelectorEventLoop()
        try:
            return loop.run_until_complete(_send())
        finally:
            loop.close()

    def test_health_and_frontend_shell(self) -> None:
        res = self.request("GET", "/api/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "ok")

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

        # Lookup by bare barcode afterwards
        lookup = self.request("GET", "/api/barcode/8909998887771?facility_id=1")
        self.assertEqual(lookup.status_code, 200)
        self.assertTrue(lookup.json()["found"])
        self.assertEqual(lookup.json()["usable_units"], 40)

    def test_stock_out_fefo_expiry_warning_and_expired_block(self) -> None:
        # Paracetamol at facility 1 has 35u expiring in 18d (critical) and 140u in 210d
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

        # Amoxicillin at facility 1 has 16 usable + 10 expired. Trying to sell 20 must fail!
        bad_sell = self.request(
            "POST",
            "/api/stock-out",
            json={"facility_id": 1, "barcode": "8901234560028", "units": 20},
        )
        self.assertEqual(bad_sell.status_code, 400)
        self.assertIn("partner shop", bad_sell.json()["detail"].lower())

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

        net_after = self.request("GET", "/api/network/search?query=Amoxicillin&facility_id=1").json()["items"][0]["shops"]
        city_after = next(s for s in net_after if s["facility_id"] == city_shop["facility_id"])
        central_after = next(s for s in net_after if s["facility_id"] == 1)
        self.assertEqual(city_after["usable_units"], before_city - 15)
        self.assertEqual(central_after["usable_units"], 31)

    def test_all_five_intelligence_modules_and_dashboard(self) -> None:
        dash = self.request("GET", "/api/dashboard?facility_id=1")
        self.assertEqual(dash.status_code, 200)
        d = dash.json()
        self.assertEqual(len(d["charts"]["expiry_pie"]["values"]), 4)
        self.assertEqual(len(d["charts"]["demand_pie"]["values"]), 3)
        self.assertEqual(len(d["charts"]["consumption_trend"]["values"]), 14)

        intel = self.request("GET", "/api/intelligence/summary?facility_id=1")
        self.assertEqual(intel.status_code, 200)
        summary = intel.json()
        self.assertTrue(len(summary["stockout"]) > 0)
        self.assertTrue(len(summary["expiry"]) > 0)
        self.assertTrue(len(summary["redistribution"]) > 0)
        self.assertTrue(len(summary["procurement"]["buy_recommendations"]) > 0)
        self.assertTrue(len(summary["procurement"]["least_bought_advisories"]) > 0)
        self.assertTrue(len(summary["decisions"]) > 0)


if __name__ == "__main__":
    unittest.main()
