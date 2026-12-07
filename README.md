# Pharmacy_check

Smart pharmacy inventory, barcode POS, cross-facility stock visibility, and 5-module supply-chain intelligence platform powered by Python, FastAPI, and SQLite.

## Key Capabilities

- **Barcode Stock-In & Sell (FEFO POS):** Scan 1D/2D barcodes via webcam (`html5-qrcode`) or USB scanner (plus custom `CODE|NAME|RATE|EXPIRY` QR payloads) to auto-fill medicine details & rates, enter units received or sold, automatically deduct via First-Expired First-Out (FEFO), and surface prior expiry alerts.
- **Expiry Date Monitoring:** Compares every batch against today's date (`Expired`, `Expiring <=30d`, `Warning 31-90d`, `Safe`).
- **Multi-Facility Network Finder:** Search medicine availability across your main shop and partner medical shops, with distance/travel times and one-click stock transfers.
- **Dashboards & Charts:** Pie/donut charts for expiry health and demand tiers (High Demand vs. Least Bought), bar comparisons, and 14-day consumption trends.
- **5 Intelligence Modules:**
  1. **Predictive Stockout Intelligence**
  2. **Medicine Expiry Intelligence**
  3. **Smart Resource Redistribution**
  4. **Intelligent Procurement Planning** (including least-bought advisories)
  5. **AI Decision Intelligence** (explaining *why*, *which facilities*, and *which action*)

## Running Locally

```powershell
python app.py
```

Then open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser.

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
