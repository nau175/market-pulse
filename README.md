# Market Pulse

Financial analytics platform that automates the daily workflow of a junior financial analyst — from data collection to statistical analysis to ML-driven insights to AI-generated briefings.

---

## What This Project Does

Junior analysts at financial institutions spend their mornings doing the same thing: pulling market data, checking for unusual activity, running analysis, and writing briefings for senior staff. Market Pulse automates that entire workflow.

The system ingests real market data for major US equities, stores it in a PostgreSQL database with full data quality tracking, and builds analytical layers on top — statistical analysis, machine learning, and AI-generated commentary grounded in verified computations. The result is a live dashboard where you can monitor markets, explore predictions, and ask questions in plain English.

---

## Architecture

```
DATA LAYER
  Yahoo Finance API  ->  Fetcher  ->  Cleaner  ->  PostgreSQL
  SEC EDGAR API      ->  Filing Fetcher  ->  Text Files (for RAG)

ANALYTICAL LAYER
  PostgreSQL  ->  Statistical Analysis (volatility, regimes, hypothesis tests)
            ->  ML Model (XGBoost regime classifier)
            ->  SHAP Explainer (individual prediction reasoning)

INTELLIGENCE LAYER
  Natural Language  ->  SQL Query Generator  ->  PostgreSQL  ->  Answer
  User Question     ->  RAG over SEC Filings (ChromaDB)     ->  Cited Answer
  Computed Data     ->  LLM Commentary + Validation         ->  Briefing

PRESENTATION
  All outputs  ->  Plotly Dash Dashboard (5 tabs)  ->  Deployed on Render
```

---

## Technical Decisions

**Volatility regime classification instead of price direction prediction.**
Predicting whether a stock goes up or down tomorrow is largely noise — daily price movements in efficient markets are near-random. Volatility clusters persistently: high-volatility days tend to follow high-volatility days. This creates a learnable signal with direct applications in risk management and portfolio hedging.

**Log returns instead of raw prices for all statistical analysis.**
Stock prices are non-stationary — their mean and variance change over time. Most statistical methods assume stationarity. Log returns are approximately stationary, making statistical tests mathematically valid. Confirmed with ADF (Augmented Dickey-Fuller) stationarity tests on each ticker.

**Threshold-based regime detection instead of clustering.**
K-means clustering ignores temporal structure — it could assign a Monday and a Friday six months later to the same cluster despite being in completely different market environments. Financial regimes persist over time. A threshold approach using rolling volatility percentiles respects that temporal ordering and is directly interpretable.

**Upsert logic instead of plain INSERT for database writes.**
Running the data pipeline twice should update existing records, not create duplicates. PostgreSQL's `INSERT ... ON CONFLICT ... DO UPDATE` ensures exactly one row per ticker per date, regardless of how many times the pipeline runs.

**10-K and 10-Q SEC filings instead of earnings call transcripts for RAG.**
SEC EDGAR does not host earnings call transcripts. 10-K (annual) and 10-Q (quarterly) filings are the primary source — audited, structured, and always available. They contain Management Discussion & Analysis sections where executives explain performance, risks, and outlook in detail.

**DECIMAL(12,4) instead of FLOAT for price storage.**
Floating-point arithmetic introduces rounding errors that compound across financial calculations. DECIMAL stores exact values. Standard practice in financial systems.

**Three distinct missing-value handling strategies.**
Not all missing data is the same. Market holidays are legitimate gaps. Interior gaps on trading days are data errors (forward-fill and flag). Missing values at series boundaries indicate new listings or delistings. Each case gets different treatment with transparent flagging.

**Separation of concerns across pipeline modules.**
The fetcher only fetches. The cleaner only cleans. The storage layer only reads and writes. The orchestrator coordinates them. If something breaks, you know exactly which module failed and each module is independently testable.

---

## Tech Stack

**Data:** Python, pandas, yfinance, requests (SEC EDGAR)

**Database:** PostgreSQL, psycopg2, SQLAlchemy

**Statistics:** scipy, statsmodels

**Machine Learning:** scikit-learn, XGBoost, Optuna, SHAP

**AI/NLP:** OpenAI API (embeddings + chat), ChromaDB

**Dashboard:** Plotly, Dash, Dash Bootstrap Components

**Deployment:** Render

---

## Project Status

| Phase | Description | Status |
|-------|-------------|--------|
| Phase 0 | Environment and project setup | Complete |
| Phase 1 | Data infrastructure (pipeline, cleaning, storage, SEC filings) | Complete |
| Phase 2 | Statistical analysis engine (stationarity, volatility, regimes, hypothesis testing) | In progress |
| Phase 3 | Machine learning pipeline (XGBoost, Optuna, SHAP) | Planned |
| Phase 4 | Intelligence layer (NL-to-SQL, RAG, LLM commentary with validation) | Planned |
| Phase 5 | Dashboard and presentation | Planned |
| Phase 6 | Deployment and documentation | Planned |

---

## Data Pipeline (Phase 1)

The pipeline processes 5 major US equities (AAPL, MSFT, JPM, GOOGL, AMZN) with 2 years of daily data.

**Pipeline flow:**
1. Fetch raw OHLCV data from Yahoo Finance (with validation and error handling)
2. Clean data: flatten MultiIndex columns, handle missing values by case, validate price relationships
3. Compute derived columns: log returns, normalised daily range, 20-day volume moving average, volume ratio
4. Store to PostgreSQL with upsert logic (zero duplicates on repeated runs)
5. Fetch 10-K and 10-Q filings from SEC EDGAR for each ticker

**Data quality approach:**
- Every cleaning intervention is flagged with `data_quality_flag = True` on the affected row
- A `QualityReport` dataclass tracks: total rows, flagged rows, validation failures, and warnings
- The pipeline never silently modifies data — every change is logged and traceable

**Pipeline report:**
Running the orchestrator produces a structured report showing: rows fetched, cleaned, and stored per ticker; quality flags triggered; SEC filings downloaded; and any errors encountered.

---

## How to Run

**Prerequisites:** Python 3.9+, PostgreSQL installed and running.

**Setup:**

```bash
git clone https://github.com/nausheenshah/market-pulse.git
cd market-pulse
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

**Database setup:**

```bash
psql -U postgres
```

```sql
CREATE DATABASE market_pulse;
CREATE USER market_user WITH PASSWORD 'your_password';
GRANT ALL PRIVILEGES ON DATABASE market_pulse TO market_user;
```

**Environment variables:**

Create a `.env` file in the project root:

```
DB_HOST=localhost
DB_NAME=market_pulse
DB_USER=market_user
DB_PASSWORD=your_password
DB_PORT=5432
OPENAI_API_KEY=your_key_here
```

**Run the pipeline:**

```python
from src.pipeline.orchestrator import run_full_pipeline

report = run_full_pipeline(
    tickers=["AAPL", "MSFT", "JPM", "GOOGL", "AMZN"],
    start_date="2022-01-01",
    end_date="2024-01-01"
)
print(report.summary())
```

**Run tests:**

```bash
pytest tests/ -v -s
```

---

## Limitations

- Market data sourced from Yahoo Finance via yfinance, which has known data quality issues for certain periods and international markets. Sufficient for US large-cap equities over recent history.
- SEC filing text extraction uses Python's built-in HTML parser, which may miss content in complex table structures or embedded documents.
- The pipeline currently runs on-demand, not on a schedule. A production system would use a scheduler (cron, Airflow) for automated daily ingestion.
- Single-machine PostgreSQL instance. A production deployment would use a managed database service with backups and monitoring.
