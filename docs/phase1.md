### **PHASE 1 — Data Infrastructure

#### **Duration: Days 2-7

#### **Objective: A production-quality data pipeline that fetches, validates, cleans, and stores financial market data and earnings transcripts in PostgreSQL.

---

#### **Why This Phase Exists

The entire project depends on clean, reliable data. Every analysis you run, every model you train, every LLM response you generate is only as good as the data underneath it. A sloppy data layer means every downstream result is suspect. This is not the exciting phase. It is the most important phase.

A recruiter reviewing your code will look at how you handle data quality first. It is the fastest signal of whether you have professional instincts or student instincts.

---

#### **Module 1.1 — Understanding Financial OHLCV Data

**\[CORE\] — Understand completely before writing a single line of fetching code.

OHLCV stands for Open, High, Low, Close, Volume. These are the five data points recorded for every trading period.

**Open:** The price at which the first trade of the period occurred.

**High:** The highest price reached during the period.

**Low:** The lowest price reached during the period.

**Close:** The price of the last trade of the period. This is the most important value for most analyses.

**Adjusted Close:** The closing price adjusted backward for dividends and stock splits. This is what you must use for any return calculation. If Apple paid a $1 dividend and you don't adjust for it, your return calculation will show a fake price drop on the ex-dividend date. This is a common student mistake that signals you don't understand financial data.

**Volume:** Number of shares traded during the period.

**What yfinance gives you:** `yf.download()` returns a DataFrame with these columns for whatever tickers and date range you specify. It provides adjusted close automatically. Know this: yfinance data is sourced from Yahoo Finance, which has known data quality issues for certain periods and certain international markets. For US large-cap stocks going back 5-10 years, it is sufficiently reliable for a portfolio project.

**Market holidays:** Stock markets are closed on weekends and public holidays. Your data will have gaps on these days. This is not missing data — it is correct. Your cleaning pipeline must distinguish between legitimate gaps (holidays) and illegitimate gaps (data errors).

---

#### **Module 1.2 — Building the Data Fetcher

**\[PROJECT\]** File: `src/pipeline/fetcher.py`

This module's responsibility is one thing only: fetch raw data from the yfinance API and return it as a raw, unmodified DataFrame. No cleaning here. Separation of concerns is a professional coding principle — each module does exactly one thing.

**What you must understand before writing this:**

The `yf.download()` function signature:

python  
yf.download(  
    tickers,        \# string or list of strings  
    start,          \# "YYYY-MM-DD"  
    end,            \# "YYYY-MM-DD"    
    interval,       \# "1d" for daily, "1h" for hourly  
    auto\_adjust,    \# True to get adjusted prices automatically  
    progress        \# False to suppress download progress bar  
)

When you pass multiple tickers, yfinance returns a DataFrame with a MultiIndex column structure: (price\_type, ticker). You will need to handle this differently than single-ticker fetches. Understand this before you code it.

**The fetcher class:**

python  
import yfinance as yf  
import pandas as pd  
import logging  
from typing import Optional

logger \= logging.getLogger(\_\_name\_\_)

class MarketDataFetcher:  
    """  
    Fetches raw OHLCV data from Yahoo Finance.  
      
    Responsibilities:  
    \- API calls to yfinance  
    \- Basic API error handling  
    \- Return raw data only — no cleaning  
      
    Not responsible for:  
    \- Data cleaning or validation (that's cleaner.py)  
    \- Database storage (that's storage.py)  
    """  
      
    VALID\_INTERVALS \= {"1d", "1wk", "1mo"}  
      
    def \_\_init\_\_(self):  
        self.logger \= logging.getLogger(self.\_\_class\_\_.\_\_name\_\_)  
      
    def fetch\_single(  
        self,   
        ticker: str,   
        start\_date: str,   
        end\_date: str,  
        interval: str \= "1d"  
    ) \-\> Optional\[pd.DataFrame\]:  
        """  
        Fetch OHLCV data for a single ticker.  
          
        Parameters:  
            ticker: Stock symbol (e.g., "AAPL")  
            start\_date: "YYYY-MM-DD"  
            end\_date: "YYYY-MM-DD"  
            interval: Data frequency  
              
        Returns:  
            DataFrame with OHLCV columns, DatetimeIndex  
            None if fetch fails  
        """  
        \# Your implementation here  
        pass  
      
    def fetch\_multiple(  
        self,  
        tickers: list\[str\],  
        start\_date: str,  
        end\_date: str,  
        interval: str \= "1d"  
    ) \-\> dict\[str, pd.DataFrame\]:  
        """  
        Fetch OHLCV data for multiple tickers.  
          
        Returns:  
            Dictionary mapping ticker \-\> DataFrame  
            Failed tickers are logged and excluded  
        """  
        \# Your implementation here  
        pass  
      
    def \_validate\_inputs(  
        self,   
        ticker: str,   
        start\_date: str,   
        end\_date: str,   
        interval: str  
    ) \-\> None:  
        """  
        Validate inputs before making API call.  
        Raises ValueError with descriptive message if invalid.  
        """  
        \# Your implementation here  
        pass

**What your implementation must handle:**

API failures — yfinance occasionally returns empty DataFrames without raising an error. You must check `if df.empty` after every fetch and log a warning.

Ticker not found — some tickers return empty data silently. Handle this.

Date validation — start must be before end. End cannot be in the future.

Interval validation — only accept values in VALID\_INTERVALS.

**Common mistake:** Catching all exceptions with a bare `except:` clause. This hides bugs. Catch specific exceptions: `except (ValueError, ConnectionError)`. Log the full error message. Re-raise if you cannot handle it.

**Quality standard:** Every fetch returns either a valid non-empty DataFrame or None with a logged explanation. The code never crashes silently.

---

#### **Module 1.3 — Building the Data Cleaner

**\[PROJECT\]** File: `src/pipeline/cleaner.py`

This module receives raw data from the fetcher and returns clean, validated, analysis-ready data. It is the most important module for data quality.

**What financial data cleaning specifically requires:**

**Adjusted prices:** Confirm that you are working with adjusted close prices for any return calculation. Document explicitly in code comments which columns are adjusted and which are not.

**Corporate actions:** Stock splits cause the price to drop by a factor (e.g., a 4-for-1 split makes a $400 stock become $100 overnight). Without adjustment this looks like a catastrophic price crash. yfinance handles this with `auto_adjust=True` — verify it.

**Return calculation:** Never analyze raw prices for statistical purposes. Prices are non-stationary (they trend). Returns are approximately stationary. Log returns specifically are preferred in finance: `log_return = ln(price_t / price_t-1)`. You will understand why stationarity matters in Phase 2\.

**Missing values in financial data — the three cases:**

Case 1: Missing because of a market holiday → not an error, do not interpolate, forward-fill is acceptable for some analyses but must be explicit.

Case 2: Missing because of data error → flag it, do not silently fill it.

Case 3: Missing at the start or end of a series → usually a new listing or delisted stock, document this.

**The cleaner class must produce:**

A cleaned DataFrame with these computed additions:

* `log_return`: log(close\_t / close\_t-1)  
* `daily_range`: (high \- low) / close — normalized daily price range  
* `volume_ma_20`: 20-day moving average of volume  
* `volume_ratio`: volume / volume\_ma\_20 — is today's volume unusual?  
* `data_quality_flag`: boolean, True if any cleaning intervention was applied to this row

**Quality standard:** After cleaning, you can verify: no NaN values in return columns except the first row (expected), all prices are positive, high \>= close \>= low \>= 0 for every row, date index is a proper DatetimeIndex with business day frequency.

Write a `validate()` method that runs all these checks and returns a quality report dictionary. This is the method you call after every clean operation. If validation fails, the cleaner raises a DataQualityError with specific details.

---

#### **Module 1.4 — Building the Storage Layer

**\[PROJECT\]** File: `src/pipeline/storage.py`

This module handles all PostgreSQL interactions. It uses SQLAlchemy for DataFrame operations and psycopg2 for direct SQL queries.

**What you must understand about database design before coding:**

**Why store in a database at all?** Because CSV files are not queryable, not transactional, not concurrent, and not scalable. A database lets you write SQL across your data. This is why the SQL layer of this project exists — your analytical queries will be written against this database.

**Your schema — understand this completely:**

sql  
\-- Stores every price record  
CREATE TABLE IF NOT EXISTS market\_data (  
    id SERIAL PRIMARY KEY,  
    ticker VARCHAR(10) NOT NULL,  
    date DATE NOT NULL,  
    open DECIMAL(12, 4),  
    high DECIMAL(12, 4),  
    low DECIMAL(12, 4),  
    close DECIMAL(12, 4),  
    adj\_close DECIMAL(12, 4),  
    volume BIGINT,  
    log\_return DECIMAL(10, 6),  
    daily\_range DECIMAL(10, 6),  
    volume\_ratio DECIMAL(10, 4),  
    data\_quality\_flag BOOLEAN DEFAULT FALSE,  
    created\_at TIMESTAMP DEFAULT CURRENT\_TIMESTAMP,  
    UNIQUE(ticker, date)  \-- No duplicate records for same ticker+date  
);

\-- Index for fast querying by ticker and date range  
CREATE INDEX IF NOT EXISTS idx\_market\_data\_ticker\_date   
ON market\_data(ticker, date);

\-- Stores computed volatility regimes  
CREATE TABLE IF NOT EXISTS volatility\_regimes (  
    id SERIAL PRIMARY KEY,  
    ticker VARCHAR(10) NOT NULL,  
    date DATE NOT NULL,  
    realized\_vol\_20d DECIMAL(10, 6),  
    regime VARCHAR(10),  \-- 'high', 'low', 'transition'  
    regime\_confidence DECIMAL(5, 4),  
    UNIQUE(ticker, date)  
);

\-- Stores ML predictions  
CREATE TABLE IF NOT EXISTS ml\_predictions (  
    id SERIAL PRIMARY KEY,  
    ticker VARCHAR(10) NOT NULL,  
    prediction\_date DATE NOT NULL,  
    predicted\_regime VARCHAR(10),  
    confidence DECIMAL(5, 4),  
    model\_version VARCHAR(50),  
    created\_at TIMESTAMP DEFAULT CURRENT\_TIMESTAMP  
);

**Why DECIMAL not FLOAT for prices?** Because floating-point arithmetic introduces tiny rounding errors that accumulate in financial calculations. DECIMAL stores exact values. This is standard in financial systems.

**Why the UNIQUE constraint on (ticker, date)?** Because if you run your pipeline twice on the same day, you should update the existing record, not create duplicates. The `ON CONFLICT` clause in PostgreSQL handles this — look up "PostgreSQL UPSERT" when you implement this.

**Quality standard:** Your storage layer implements upsert (insert or update on conflict), not naive insert. Running the pipeline twice produces no duplicates. All reads return DataFrames with proper dtypes. The connection is always closed — use context managers or try/finally blocks.

---

#### **Module 1.5 — SEC EDGAR Transcript Fetcher

**\[PROJECT\]** File: integrated into `src/pipeline/fetcher.py` as a separate class `TranscriptFetcher`

This fetches earnings call transcripts for your tickers from SEC EDGAR. These are the documents your RAG system will search.

**What SEC EDGAR is:** The Securities and Exchange Commission's public database of all filings by public companies. Earnings call transcripts are often filed as 8-K forms. EDGAR has a free public API: `https://efts.sec.gov/LATEST/search-index?q="earnings+call"&dateRange=custom&startdt=2023-01-01&enddt=2024-01-01&entity=Apple`

**What you need from EDGAR:**

The 10-Q and 10-K filings contain the most structured financial information. Earnings call transcripts specifically are in 8-K filings. For this project, fetch the last 4 quarterly earnings transcripts for each ticker. Store them as text files in `data/transcripts/`.

**Implementation approach:**

The EDGAR full-text search API endpoint is: `https://efts.sec.gov/LATEST/search-index`

You will need to handle: rate limiting (EDGAR requires max 10 requests per second, add `time.sleep(0.1)` between requests), pagination, and HTML parsing to extract clean text from SEC filings which come as HTML documents.

Use `requests` for HTTP calls and `html.parser` from Python's standard library for basic HTML parsing. Do not add BeautifulSoup as a dependency — Python's built-in parser is sufficient and adding dependencies without necessity is not professional.

**Quality standard:** For each ticker, at least 2 earnings transcripts downloaded and stored as clean UTF-8 text files. File naming convention: `{ticker}_{year}Q{quarter}.txt`. Total size should be at least 50KB per transcript — if you're getting tiny files, you're not parsing the HTML correctly.

---

#### Module 1.6 — Pipeline Orchestrator

**\[PROJECT\]** File: `src/pipeline/__init__.py` or a new `orchestrator.py`

This is the single entry point that calls all pipeline modules in the correct order.

python  
def run\_full\_pipeline(tickers: list\[str\], start\_date: str, end\_date: str):  
    """  
    Orchestrates the complete data pipeline.  
      
    Steps:  
    1\. Fetch OHLCV data for all tickers  
    2\. Clean and validate each ticker's data  
    3\. Store to PostgreSQL with upsert  
    4\. Fetch earnings transcripts for each ticker  
    5\. Return a pipeline report: what succeeded, what failed, quality metrics  
    """  
    pass

The pipeline report is important. It should tell you: how many rows loaded per ticker, any data quality flags triggered, any tickers that failed, date ranges successfully loaded. This is how production pipelines communicate their results.

**Quality Gate Phase 1:**

Run your full pipeline for these 5 tickers: AAPL, MSFT, JPM, GOOGL, AMZN. Two years of daily data.

Then verify by querying your database directly in psql:

sql  
\-- Should return 5 rows with \~500 rows each  
SELECT ticker, COUNT(\*) as rows, MIN(date), MAX(date)   
FROM market\_data   
GROUP BY ticker;

\-- Should return no nulls in return columns after row 1  
SELECT ticker, COUNT(\*)   
FROM market\_data   
WHERE log\_return IS NULL AND date \> (  
    SELECT MIN(date) FROM market\_data WHERE ticker \= market\_data.ticker  
)  
GROUP BY ticker;

\-- Should return no duplicate ticker+date combinations    
SELECT ticker, date, COUNT(\*)   
FROM market\_data   
GROUP BY ticker, date   
HAVING COUNT(\*) \> 1;

All three queries must return expected results. If any check fails, fix the pipeline before proceeding. Running your transcript fetcher for all 5 tickers must produce at minimum 2 text files per ticker in `data/transcripts/`.

