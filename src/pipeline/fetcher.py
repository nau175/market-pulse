#importing necessary libraries (already installed)

import yfinance as yf #talks to Yahoo Finance API to fetch stock data
import pandas as pd #dataframe library used everywhere
import logging #records what code did 
from typing import Optional #a function might reutrn none
from datetime import datetime, date #validating date inputs
import time
import os
import re
from html.parser import HTMLParser
from pathlib import Path
logger = logging.getLogger(__name__) 
import requests

class MarketDataFetcher:
    """
    Fetches raw OHLCV data from Yahoo Finance.
    Single responsibility: API calls and returning raw data.
    Does NOT clean data. Does NOT store data.
    """
    
    VALID_INTERVALS = {"1d", "1wk", "1mo"} #curly braces for set (faster than list)

    def _validate_inputs(self, ticker: str, start_date: str,
                         end_date: str, interval: str) -> None:

        if interval not in self.VALID_INTERVALS:
            raise ValueError(
                f"Invalid interval '{interval}'. "
                f"Must be one of {self.VALID_INTERVALS}"
            )

        try:
            start = datetime.strptime(start_date, "%Y-%m-%d").date()
            end = datetime.strptime(end_date, "%Y-%m-%d").date()
        except ValueError:
            raise ValueError(
                f"Dates must be in YYYY-MM-DD format. "
                f"Got start='{start_date}', end='{end_date}'"
            )

        if start >= end:
            raise ValueError(
                f"start_date must be before end_date. "
                f"Got start={start_date}, end={end_date}"
            )

        if end > date.today():
            raise ValueError(
                f"end_date cannot be in the future. Got {end_date}"
            )

        if not ticker or not ticker.strip():
            raise ValueError("ticker cannot be empty")

    def fetch_single(self, ticker: str, start_date: str,
                     end_date: str, interval: str = "1d") -> Optional[pd.DataFrame]:

        self._validate_inputs(ticker, start_date, end_date, interval)

        try:
            df = yf.download(
                tickers=ticker,
                start=start_date,
                end=end_date,
                interval=interval,
                auto_adjust=True,
                progress=False
            )

            if df.empty:
                logger.warning(f"No data returned for ticker '{ticker}'. "
                              f"It may be invalid or delisted.")
                return None

            df['ticker'] = ticker.upper()

            logger.info(f"Fetched {len(df)} rows for {ticker} "
                       f"from {start_date} to {end_date}")
            return df

        except Exception as e:
            logger.error(f"Failed to fetch data for {ticker}: {e}")
            return None

    def fetch_multiple(self, tickers: list[str], start_date: str,
                       end_date: str, interval: str = "1d") -> dict[str, pd.DataFrame]:

        results = {}

        for ticker in tickers:
            df = self.fetch_single(ticker, start_date, end_date, interval)
            if df is not None:
                results[ticker] = df

        logger.info(f"Successfully fetched {len(results)}/{len(tickers)} tickers")
        return results



# ─── HTML Text Extractor ──────────────────────────────────────────────────

class HTMLTextExtractor(HTMLParser):
    """
    Strips HTML tags and extracts plain text content.
    
    Why build this instead of using BeautifulSoup?
    HTMLParser is built into Python — zero extra dependencies.
    BeautifulSoup is more powerful but we only need basic text
    extraction, not complex HTML navigation. Adding a dependency
    for something the standard library handles is unprofessional.
    
    How it works:
    HTMLParser reads HTML character by character. When it encounters
    a tag, it calls handle_starttag/handle_endtag. When it encounters
    text between tags, it calls handle_data. We collect all the text
    and ignore the tags.
    """
    
    # Tags whose content we skip entirely — not useful text
    SKIP_TAGS = {'script', 'style', 'meta', 'link', 'head'}
    
    def __init__(self):
        super().__init__()
        self._text_parts = []
        self._skip_depth = 0  # Track nested skip tags
    
    def handle_starttag(self, tag, attrs):
        if tag.lower() in self.SKIP_TAGS:
            self._skip_depth += 1
    
    def handle_endtag(self, tag):
        if tag.lower() in self.SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
    
    def handle_data(self, data):
        if self._skip_depth == 0:
            text = data.strip()
            if text:
                self._text_parts.append(text)
    
    def get_text(self) -> str:
        return '\n'.join(self._text_parts)
    
    @classmethod
    def extract(cls, html: str) -> str:
        """
        Class method for one-line usage:
            clean_text = HTMLTextExtractor.extract(html_string)
        """
        extractor = cls()
        extractor.feed(html)
        return extractor.get_text()


# ─── SEC EDGAR Fetcher ────────────────────────────────────────────────────

class SECFilingFetcher:
    """
    Fetches 10-K (annual) and 10-Q (quarterly) filings from SEC EDGAR.
    
    These filings feed the RAG system in Phase 4. They contain the
    Management Discussion & Analysis (MD&A) section — where executives
    explain the company's financial performance, risks, and outlook.
    
    Why 10-K/10-Q instead of earnings call transcripts?
    EDGAR does not host earnings call transcripts. 10-K and 10-Q
    filings are the primary source — audited, structured, and
    always available. Transcripts are informal secondary commentary.
    
    Does NOT clean or analyze the text — that is Phase 4 (RAG system).
    Only fetches and stores raw text files.
    """
    
    # SEC requires you to identify yourself
    # Replace with your actual name and email before running
    USER_AGENT = "MarketPulse nausheenshah175@gmail.com"
    
    # Base URLs for EDGAR's API
    TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
    SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
    ARCHIVES_BASE = "https://www.sec.gov/Archives/edgar/data"
    
    # Filing types we want
    TARGET_FORMS = {"10-K", "10-Q"}
    
    # How many filings to fetch per ticker
    # 4 gives us roughly 1 year of coverage (1 annual + 3 quarterly)
    MAX_FILINGS_PER_TICKER = 4
    
    # Seconds to wait between API requests (SEC rate limit)
    REQUEST_DELAY = 0.15
    
    def __init__(self, output_dir: str = "data/transcripts"):
        """
        Parameters:
            output_dir: Where to save the extracted text files.
                        Created automatically if it doesn't exist.
        """
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.headers = {"User-Agent": self.USER_AGENT}
        self._ticker_to_cik = None  # Lazy-loaded cache
        self.logger = logging.getLogger(self.__class__.__name__)
    
    # ── Public Methods ────────────────────────────────────────────────
    
    def fetch_filings(self, ticker: str) -> list:
        """
        Fetch recent 10-K and 10-Q filings for a single ticker.
        
        Steps:
        1. Look up the company's CIK number
        2. Get the list of their recent filings
        3. Filter to 10-K and 10-Q only
        4. Download each filing's HTML
        5. Extract clean text
        6. Save to data/transcripts/{TICKER}_{form}_{date}.txt
        
        Parameters:
            ticker: Stock symbol (e.g. "AAPL")
            
        Returns:
            List of file paths that were saved successfully.
        """
        ticker = ticker.upper()
        self.logger.info(f"[{ticker}] Starting SEC filing fetch")
        
        # Step 1: Get CIK
        cik = self._get_cik(ticker)
        if cik is None:
            self.logger.error(
                f"[{ticker}] Could not find CIK number. "
                f"Ticker may not be a US-listed company."
            )
            return []
        
        # Step 2-3: Get filing list, filtered
        filings = self._get_recent_filings(cik, ticker)
        if not filings:
            self.logger.warning(f"[{ticker}] No 10-K/10-Q filings found")
            return []
        
        # Step 4-6: Download, extract, save each filing
        saved_files = []
        for filing in filings:
            filepath = self._download_and_save_filing(
                cik, filing, ticker
            )
            if filepath:
                saved_files.append(filepath)
        
        self.logger.info(
            f"[{ticker}] Saved {len(saved_files)}/{len(filings)} filings"
        )
        return saved_files
    
    def fetch_multiple(self, tickers: list) -> dict:
        """
        Fetch filings for multiple tickers.
        
        Returns:
            Dictionary: {"AAPL": [filepath1, filepath2, ...], ...}
        """
        results = {}
        for ticker in tickers:
            results[ticker] = self.fetch_filings(ticker)
        return results
    
    # ── Step 1: Ticker to CIK Lookup ──────────────────────────────────
    
    def _get_cik(self, ticker: str) -> Optional[str]:
        """
        Convert a stock ticker to SEC's CIK (Central Index Key) number.
        
        CIK is EDGAR's unique company identifier. AAPL's CIK is 320193.
        We need it because EDGAR's filing API uses CIK, not tickers.
        
        The ticker-to-CIK mapping is downloaded once and cached.
        It's a single JSON file listing every public company.
        """
        if self._ticker_to_cik is None:
            self._ticker_to_cik = self._load_ticker_map()
        
        return self._ticker_to_cik.get(ticker.upper())
    
    def _load_ticker_map(self) -> dict:
        """
        Download the full ticker-to-CIK mapping from SEC.
        Returns a dictionary: {"AAPL": "0000320193", ...}
        
        The CIK is zero-padded to 10 digits because EDGAR's API
        requires this format in URLs.
        """
        self.logger.info("Loading SEC ticker-to-CIK mapping")
        time.sleep(self.REQUEST_DELAY)
        
        try:
            response = requests.get(
                self.TICKERS_URL,
                headers=self.headers,
                timeout=30
            )
            response.raise_for_status()
            data = response.json()
        except requests.RequestException as e:
            self.logger.error(f"Failed to load ticker map: {e}")
            return {}
        
        # The JSON structure is: {"0": {"cik_str": 320193, "ticker": "AAPL", ...}}
        # We convert to: {"AAPL": "0000320193"}
        ticker_map = {}
        for entry in data.values():
            t = entry.get("ticker", "").upper()
            cik = entry.get("cik_str")
            if t and cik:
                # Zero-pad to 10 digits — EDGAR requires this format
                ticker_map[t] = str(cik).zfill(10)
        
        self.logger.info(f"Loaded {len(ticker_map)} ticker mappings")
        return ticker_map
    
    # ── Step 2-3: Get Filing List ─────────────────────────────────────
    
    def _get_recent_filings(self, cik: str, ticker: str) -> list:
        """
        Get the list of recent 10-K and 10-Q filings for a company.
        
        EDGAR's submissions endpoint returns ALL filings for a company.
        We filter to only 10-K and 10-Q, then take the most recent ones.
        
        Returns a list of dicts:
        [
            {
                "form": "10-K",
                "filing_date": "2023-11-03",
                "accession_number": "0000320193-23-000106",
                "primary_document": "aapl-20230930.htm"
            },
            ...
        ]
        """
        url = self.SUBMISSIONS_URL.format(cik=cik)
        time.sleep(self.REQUEST_DELAY)
        
        try:
            response = requests.get(
                url,
                headers=self.headers,
                timeout=30
            )
            response.raise_for_status()
            data = response.json()
        except requests.RequestException as e:
            self.logger.error(f"[{ticker}] Failed to get filings list: {e}")
            return []
        
        # The filings are in data["filings"]["recent"]
        # It contains parallel arrays: form[], filingDate[], 
        # accessionNumber[], primaryDocument[]
        recent = data.get("filings", {}).get("recent", {})
        
        forms = recent.get("form", [])
        dates = recent.get("filingDate", [])
        accessions = recent.get("accessionNumber", [])
        documents = recent.get("primaryDocument", [])
        
        # Zip them together and filter to 10-K and 10-Q
        filings = []
        for form, date, accession, doc in zip(
            forms, dates, accessions, documents
        ):
            if form in self.TARGET_FORMS and doc:
                filings.append({
                    "form": form,
                    "filing_date": date,
                    "accession_number": accession,
                    "primary_document": doc
                })
            
            # Stop once we have enough
            if len(filings) >= self.MAX_FILINGS_PER_TICKER:
                break
        
        self.logger.info(
            f"[{ticker}] Found {len(filings)} recent "
            f"10-K/10-Q filings"
        )
        return filings
    
    # ── Step 4-6: Download, Extract, Save ─────────────────────────────
    
    def _download_and_save_filing(
        self, cik: str, filing: dict, ticker: str
    ) -> Optional[str]:
        """
        Download a single filing, extract text, save to disk.
        
        The filing URL structure on EDGAR is:
        https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}
        
        Where accession number has dashes removed for the URL path.
        """
        # Build the URL
        # Accession number format: "0000320193-23-000106"
        # URL path format: "000032019323000106" (dashes removed)
        accession_path = filing["accession_number"].replace("-", "")
        
        url = (
            f"{self.ARCHIVES_BASE}/{cik.lstrip('0')}/"
            f"{accession_path}/{filing['primary_document']}"
        )
        
        # Download
        time.sleep(self.REQUEST_DELAY)
        try:
            response = requests.get(
                url,
                headers=self.headers,
                timeout=60  # SEC filings can be large
            )
            response.raise_for_status()
        except requests.RequestException as e:
            self.logger.error(
                f"[{ticker}] Failed to download "
                f"{filing['form']} ({filing['filing_date']}): {e}"
            )
            return None
        
        # Extract text from HTML
        raw_html = response.text
        clean_text = HTMLTextExtractor.extract(raw_html)
        
        # Clean up the text further
        clean_text = self._postprocess_text(clean_text)
        
        # Check minimum quality — very short files mean parsing failed
        if len(clean_text) < 5000:
            self.logger.warning(
                f"[{ticker}] {filing['form']} ({filing['filing_date']}) "
                f"extracted text is only {len(clean_text)} chars — "
                f"may indicate a parsing issue. Saving anyway."
            )
        
        # Build filename: AAPL_10-K_2023-11-03.txt
        filename = (
            f"{ticker}_{filing['form']}_{filing['filing_date']}.txt"
        )
        filepath = self.output_dir / filename
        
        # Save
        filepath.write_text(clean_text, encoding='utf-8')
        
        file_size_kb = filepath.stat().st_size / 1024
        self.logger.info(
            f"[{ticker}] Saved {filing['form']} ({filing['filing_date']}) "
            f"→ {filename} ({file_size_kb:.1f} KB)"
        )
        
        return str(filepath)
    
    def _postprocess_text(self, text: str) -> str:
        """
        Clean up extracted text to make it more readable and useful
        for the RAG system later.
        
        This is minimal cleaning — just removing noise.
        Heavy text processing happens in Phase 4 when we chunk
        and embed the documents.
        """
        # Collapse multiple blank lines into two
        # (preserves paragraph structure without huge gaps)
        text = re.sub(r'\n{3,}', '\n\n', text)
        
        # Collapse multiple spaces into one
        text = re.sub(r' {2,}', ' ', text)
        
        # Remove lines that are just dashes, underscores, or equals
        # (common formatting artifacts from HTML tables)
        text = re.sub(r'^[\-_=]{3,}$', '', text, flags=re.MULTILINE)
        
        # Strip leading/trailing whitespace
        text = text.strip()
        
        return text
    
    # ── Summary ───────────────────────────────────────────────────────
    
    def get_filing_summary(self) -> list:
        """
        List all downloaded filing files with their sizes.
        Useful for verifying the download pipeline worked.
        
        Returns list of dicts:
        [
            {"filename": "AAPL_10-K_2023-11-03.txt", "size_kb": 245.3},
            ...
        ]
        """
        files = []
        for filepath in sorted(self.output_dir.glob("*.txt")):
            files.append({
                "filename": filepath.name,
                "size_kb": round(filepath.stat().st_size / 1024, 1)
            })
        return files