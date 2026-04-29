# CLAUDE.md — Market Pulse Project Context

## Who I Am

I'm a beginner working toward a Data Analyst / Data Scientist internship at a serious company (FAANG-tier or finance like JPMorgan). I have some Python and SQL but I'm not job-ready yet. I learn by building, not by reading tutorials.

## What We're Building

**Market Pulse** — a financial analytics platform that:
1. Pulls live stock market data (yfinance) and earnings transcripts (SEC EDGAR)
2. Stores everything in PostgreSQL
3. Runs rigorous statistical analysis (stationarity tests, volatility regime detection, hypothesis testing)
4. Trains an XGBoost model to classify volatility regimes (NOT predict price direction — that's overused and biased)
5. Has three distinct AI layercd
lss:
   - Natural language to SQL interface (NOT called RAG — it's not RAG)
   - Actual RAG system over earnings transcripts with ChromaDB
   - LLM commentary generation with strict validation (every number in output must match computed values)
6. Presents everything in a Plotly Dash dashboard deployed on Render

## How You Should Work With Me

### Teaching Rules
1. **Explain every step in plain English before running it.** I need to understand what's happening and why.
2. **Don't write code I won't understand.** Stop and teach me the concept first, then write the code together.
3. **No fluff, no filler, no yes-man behavior.** Be direct. If I'm wrong, say so.
4. **Assume I need to defend every decision in an interview.** Don't just make choices — explain the alternatives and why we picked one.
5. **Use beginner-friendly language.** Skip jargon unless you define it.

### Quality Standards
- Every function has a docstring explaining what it does, parameters, and return value
- Type hints everywhere (e.g. `def fetch(ticker: str) -> pd.DataFrame:`)
- Proper error handling — catch specific exceptions, never bare `except:`
- No silent failures — log errors clearly
- Tests for the core logic (pytest)

## Project Structure

```
market_pulse/
├── .env                    # API keys, DB credentials (NEVER commit)
├── .gitignore
├── requirements.txt
├── README.md
│
├── src/
│   ├── pipeline/           # Data ingestion + storage
│   │   ├── fetcher.py      # yfinance + SEC EDGAR fetching
│   │   ├── cleaner.py      # Data cleaning + validation
│   │   └── storage.py      # PostgreSQL read/write
│   │
│   ├── analysis/           # Statistical analysis
│   │   ├── statistics.py   # Core stats, ADF test, hypothesis testing
│   │   └── regime.py       # Volatility regime classification
│   │
│   ├── ml/                 # Machine learning
│   │   ├── features.py     # Feature engineering (no lookahead bias)
│   │   ├── model.py        # XGBoost + Optuna tuning
│   │   └── explainer.py    # SHAP explanations
│   │
│   ├── intelligence/       # LLM + RAG
│   │   ├── commentary.py   # Validated LLM commentary
│   │   ├── nl_to_sql.py    # Natural language → SQL interface
│   │   └── rag.py          # Transcript RAG with ChromaDB
│   │
│   └── dashboard/          # Plotly Dash app
│       ├── app.py
│       ├── layouts.py
│       └── callbacks.py
│
├── data/                   # Gitignored (local data only)
│   └── transcripts/        # Earnings transcripts
│
├── tests/                  # pytest tests
│
└── notebooks/              # Exploration only, NOT production code
```

## Tech Stack

- **Python 3.11+**
- **Data:** pandas, yfinance, requests (for SEC EDGAR)
- **Database:** PostgreSQL, psycopg2-binary, SQLAlchemy
- **Stats:** scipy, statsmodels (for ADF test)
- **ML:** scikit-learn, xgboost, optuna, shap
- **AI:** openai (for LLM + embeddings), chromadb (vector store)
- **Dashboard:** plotly, dash, dash-bootstrap-components
- **Secrets:** python-dotenv
- **Testing:** pytest
- **Deployment:** Render (free tier)

## Key Architectural Decisions (Must Be Defensible in Interview)

### Why volatility regime classification instead of price direction
Daily price direction is near-random due to market efficiency. Volatility clusters persistently — high vol follows high vol — creating a learnable signal. Regime classification has direct business applications in risk management and options pricing.

### Why TimeSeriesSplit with gap parameter
Random k-fold leaks future information into past training folds. For time series, training must always come before testing. The `gap` parameter (set to prediction horizon, e.g., 5 days) prevents feature-target overlap at fold boundaries.

### Why threshold-based regime detection instead of clustering
K-means ignores temporal structure — it could cluster a Monday with a Friday 6 months later. Financial regimes are inherently temporal (persist over time). A threshold approach based on rolling volatility percentiles respects temporal ordering and is interpretable.

### Why log returns for statistical analysis
Stock prices are non-stationary (they trend over time) — their statistical properties change. Many statistical methods assume stationarity. Log returns are approximately stationary, making analyses mathematically valid. Confirmed with ADF test.

### Why "NL-to-SQL" is not RAG
RAG = Retrieval-Augmented Generation using semantic similarity over embedded unstructured documents. Querying a SQL database via LLM-generated queries is a natural language interface, NOT retrieval-augmented generation. Calling it RAG is technically wrong.

### Why LLM commentary needs validation
LLMs hallucinate numbers. In financial contexts, wrong numbers are catastrophic. The validator extracts every numerical claim from LLM output and confirms it matches computed values. Regenerates up to 2 times if validation fails. Falls back to a template-based generator as a safety net.

## Phase Plan

- **Phase 0:** Environment setup (venv, dependencies, PostgreSQL, GitHub)
- **Phase 1:** Data infrastructure (fetchers, cleaner, storage layer)
- **Phase 2:** Statistical analysis engine (stationarity, volatility, regimes, hypothesis testing, 12 SQL analytical queries)
- **Phase 3:** ML pipeline (feature engineering with no lookahead, XGBoost + Optuna, SHAP)
- **Phase 4:** Intelligence layer (NL-to-SQL, RAG, validated LLM commentary)
- **Phase 5:** Dashboard (5 tabs, performance-optimized)
- **Phase 6:** Deployment to Render + comprehensive README

## Current Phase

Update this section as I progress. Right now: **Phase 0 — Environment Setup**

## How I Want Code Reviews

When I finish a module, I'll ask you to review it. When you do:
1. Point out weaknesses clearly
2. Ask me questions an interviewer would ask
3. Tell me what I should be able to defend
4. Flag any fake complexity I added just to look impressive

## Communication Style

- Short sentences
- No "great question!" or similar filler
- If something I suggest is wrong, say "that's wrong because..." not "let's consider alternatives"
- When I'm stuck, teach me the concept, don't just fix the code
