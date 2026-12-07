# Pharmacy_check
# Pharmacy_check – Smart Pharmacy Inventory Management System

A web-based pharmacy inventory management platform designed to simplify stock management, improve inventory visibility, and support smarter pharmacy operations.

## About the Project

**Pharmacy_check** aims to make pharmacy inventory management more organized and efficient through a centralized digital platform. It brings inventory-related workflows, data management, and a user-friendly interface together to help pharmacies manage their stock more effectively.

The project combines a Python-based backend with a web interface built using HTML, CSS, and JavaScript.

## Key Objectives

- Simplify pharmacy inventory management.
- Improve visibility into available stock.
- Organize inventory-related information.
- Reduce manual effort in routine inventory workflows.
- Provide a foundation for intelligent, data-driven pharmacy operations.

## Technology Stack

| Component | Technology |
|---|---|
| Backend | Python |
| Frontend | HTML, CSS, JavaScript |
| Database | Project-configured database |
| Architecture | Modular routes and services |
| Testing | Python test suite |

## Project Structure

```text
Pharmacy_check/
│
├── app.py
├── config.py
├── database/
├── routes/
├── services/
├── static/
│   ├── css/
│   └── js/
├── templates/
├── tests/
├── data/
├── requirements.txt
├── .gitignore
└── README.md
```

## Getting Started
Then open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser.
The browser link .

### 1. Clone the repository

```bash
git clone https://github.com/saimounikapallela/Pharmacy_check.git
```

### 2. Navigate to the project

```bash
cd Pharmacy_check
```

### 3. Create a virtual environment

```bash
python -m venv .venv
```

### 4. Activate the environment

**Windows:**

```powershell
.venv\Scripts\activate
```

### 5. Install dependencies

```bash
pip install -r requirements.txt
```

### 6. Run the application

Check the application startup configuration in `app.py` and follow its configured run command.

## Future Scope

- Enhanced inventory analytics and reporting.
- More intelligent stock monitoring.
- Improved inventory optimization.
- Additional automation for pharmacy workflows.



*Pharmacy_check – Building smarter and more organized pharmacy inventory workflows.*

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
