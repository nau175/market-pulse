import logging
from dataclasses import dataclass, field
from typing import List, Dict
from datetime import datetime

from src.pipeline.fetcher import MarketDataFetcher, SECFilingFetcher
from src.pipeline.cleaner import DataCleaner, DataQualityError
from src.pipeline.storage import StorageLayer

logger = logging.getLogger(__name__)


# ─── Pipeline Report ─────────────────────────────────────────────────────

@dataclass
class TickerReport:
    """Result of processing a single ticker through the pipeline."""
    ticker: str
    success: bool
    rows_fetched: int = 0
    rows_cleaned: int = 0
    rows_stored: int = 0
    quality_flagged_rows: int = 0
    filings_downloaded: int = 0
    error: str = ""


@dataclass
class PipelineReport:
    """
    Full report from a pipeline run.

    - Did everything work?
    - How much data was loaded?
    - What failed and why?

    In production systems, this report gets logged, emailed to the
    team, or displayed on a monitoring dashboard.
    """
    started_at: str = ""
    finished_at: str = ""
    tickers_requested: int = 0
    tickers_succeeded: int = 0
    tickers_failed: int = 0
    total_rows_stored: int = 0
    total_filings_downloaded: int = 0
    ticker_reports: List[TickerReport] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    def summary(self) -> str:
        """Human-readable summary of the pipeline run."""
        lines = [
            "=" * 60,
            "PIPELINE REPORT",
            "=" * 60,
            f"Started:  {self.started_at}",
            f"Finished: {self.finished_at}",
            f"Tickers requested: {self.tickers_requested}",
            f"Tickers succeeded: {self.tickers_succeeded}",
            f"Tickers failed:    {self.tickers_failed}",
            f"Total rows stored: {self.total_rows_stored}",
            f"Total filings:     {self.total_filings_downloaded}",
            "-" * 60,
        ]

        for tr in self.ticker_reports:
            status = "OK" if tr.success else "FAILED"
            lines.append(
                f"  [{status}] {tr.ticker}: "
                f"{tr.rows_stored} rows, "
                f"{tr.quality_flagged_rows} flagged, "
                f"{tr.filings_downloaded} filings"
            )
            if tr.error:
                lines.append(f"         Error: {tr.error}")

        if self.errors:
            lines.append("-" * 60)
            lines.append("PIPELINE ERRORS:")
            for err in self.errors:
                lines.append(f"  - {err}")

        lines.append("=" * 60)
        return "\n".join(lines)


# ─── Pipeline Orchestrator ────────────────────────────────────────────────

class PipelineOrchestrator:
    """
    Runs the full data pipeline from fetch to storage.

    Order of operations:
    1. Test database connection (fail fast if DB is down)
    2. Create tables if they don't exist
    3. For each ticker:
       a. Fetch raw OHLCV data from yfinance
       b. Clean and validate the data
       c. Store to PostgreSQL with upsert
       d. Fetch SEC filings (10-K, 10-Q)
    4. Return a complete pipeline report

    Each ticker is processed independently. If one fails,
    the others still run. This is important — a single bad
    ticker should not prevent the rest of the pipeline from
    completing.
    """

    def __init__(self):
        self.fetcher = MarketDataFetcher()
        self.cleaner = DataCleaner()
        self.storage = StorageLayer()
        self.sec_fetcher = SECFilingFetcher()

    def run(
        self,
        tickers: List[str],
        start_date: str,
        end_date: str,
        fetch_filings: bool = True
    ) -> PipelineReport:
        """
        Execute the full pipeline.

        Parameters:
            tickers:       List of stock symbols ["AAPL", "MSFT", ...]
            start_date:    "YYYY-MM-DD" — start of data range
            end_date:      "YYYY-MM-DD" — end of data range
            fetch_filings: Whether to download SEC filings.
                           Set to False during testing to skip the
                           slow SEC API calls.

        Returns:
            PipelineReport with full details of what happened.
        """
        report = PipelineReport(
            started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            tickers_requested=len(tickers)
        )

        # ── Step 1: Verify database is reachable ──────────────────────
        if not self.storage.test_connection():
            report.errors.append(
                "Database connection failed. Pipeline cannot proceed."
            )
            report.finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            logger.error(report.summary())
            return report

        # ── Step 2: Create tables ─────────────────────────────────────
        try:
            self.storage.create_tables()
        except Exception as e:
            report.errors.append(f"Failed to create tables: {e}")
            report.finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            logger.error(report.summary())
            return report

        # ── Step 3: Process each ticker independently ─────────────────
        for ticker in tickers:
            ticker_report = self._process_ticker(
                ticker, start_date, end_date, fetch_filings
            )
            report.ticker_reports.append(ticker_report)

            if ticker_report.success:
                report.tickers_succeeded += 1
                report.total_rows_stored += ticker_report.rows_stored
                report.total_filings_downloaded += ticker_report.filings_downloaded
            else:
                report.tickers_failed += 1

        report.finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # Log the full report
        logger.info(report.summary())
        print(report.summary())

        return report

    def _process_ticker(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
        fetch_filings: bool
    ) -> TickerReport:
        """
        Process a single ticker through the full pipeline.

        Separated from run() so that one ticker's failure doesn't
        affect others. Each step is wrapped in its own try/except
        so we know exactly where a failure occurred.
        """
        tr = TickerReport(ticker=ticker.upper(), success=False)

        # ── Step 3a: Fetch raw data ───────────────────────────────────
        try:
            raw_df = self.fetcher.fetch_single(
                ticker, start_date, end_date
            )
            if raw_df is None:
                tr.error = "Fetcher returned None — ticker may be invalid"
                return tr
            tr.rows_fetched = len(raw_df)
        except Exception as e:
            tr.error = f"Fetch failed: {e}"
            return tr

        # ── Step 3b: Clean and validate ───────────────────────────────
        try:
            clean_df = self.cleaner.clean(raw_df, ticker)
            tr.rows_cleaned = len(clean_df)
            tr.quality_flagged_rows = int(
                clean_df['data_quality_flag'].sum()
            )
        except DataQualityError as e:
            tr.error = f"Data quality check failed: {e}"
            return tr
        except Exception as e:
            tr.error = f"Cleaning failed: {e}"
            return tr

        # ── Step 3c: Store to database ────────────────────────────────
        try:
            rows_stored = self.storage.upsert_market_data(
                clean_df, ticker
            )
            tr.rows_stored = rows_stored
        except Exception as e:
            tr.error = f"Storage failed: {e}"
            return tr

        # ── Step 3d: Fetch SEC filings ────────────────────────────────
        if fetch_filings:
            try:
                saved_files = self.sec_fetcher.fetch_filings(ticker)
                tr.filings_downloaded = len(saved_files)
            except Exception as e:
                # Filing fetch failure is not critical —
                # log it but don't fail the whole ticker
                logger.warning(
                    f"[{ticker}] SEC filing fetch failed: {e}. "
                    f"Continuing — market data was saved successfully."
                )
                tr.filings_downloaded = 0

        # If we got here, everything critical succeeded
        tr.success = True
        return tr


# ─── Convenience Function ────────────────────────────────────────────────

def run_full_pipeline(
    tickers: List[str],
    start_date: str,
    end_date: str,
    fetch_filings: bool = True
) -> PipelineReport:
    """
    One-line entry point for the entire pipeline.

    Usage:
        from src.pipeline.orchestrator import run_full_pipeline

        report = run_full_pipeline(
            tickers=["AAPL", "MSFT", "JPM", "GOOGL", "AMZN"],
            start_date="2022-01-01",
            end_date="2024-01-01"
        )
        print(report.summary())
    """
    orchestrator = PipelineOrchestrator()
    return orchestrator.run(tickers, start_date, end_date, fetch_filings)