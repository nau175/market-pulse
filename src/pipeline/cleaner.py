import pandas as pd
import numpy as np
import logging
from dataclasses import dataclass, field
from typing import List

logger = logging.getLogger(__name__)


# ─── Custom Exception ────────────────────────────────────────────────────────

class DataQualityError(Exception):
    """
    Raised when cleaned data fails validation and is unrecoverable.
    Separate from ValueError (bad inputs) and RuntimeError (system failures).
    Callers can catch this specifically to handle DATA QUALITY failures
    differently from other errors.
    """
    pass #from pythons base exception class, no custom logic needed


# ─── Quality Report ──────────────────────────────────────────────────────────

@dataclass
class QualityReport:
    ## all of these are filled ; quality report is like a structured report card
    """
    Structured result from validate().
    A dataclass is used instead of a plain dict so fields are typed,
    named explicitly, and accessible with dot notation (report.passed).
    """
    ticker: str
    passed: bool
    total_rows: int
    quality_flagged_rows: int #rows flagged suspicious 
    failures: List[str] = field(default_factory=list) #what speficially failed
    warnings: List[str] = field(default_factory=list)

#method to format evertyhing into a readable string for logging
    def summary(self) -> str:
        status = "PASSED" if self.passed else "FAILED"
        return (
            f"[{status}] {self.ticker} — "
            f"{self.total_rows} rows, "
            f"{self.quality_flagged_rows} flagged | "
            f"Failures: {self.failures} | "
            f"Warnings: {self.warnings}"
        )


# ─── Cleaner ─────────────────────────────────────────────────────────────────

class DataCleaner:
    """
    Cleans and enriches raw OHLCV data returned by MarketDataFetcher.

    Single responsibility: receive raw data, fix structural and quality
    problems, compute derived columns, validate the result.

    Does NOT fetch data — that is fetcher.py.
    Does NOT store data — that is storage.py.

    Column contract (output always has these columns):
        open, high, low, close, volume   — original OHLCV (close = adjusted)
        adj_close                        — alias for close, explicit label
        log_return                       — ln(close_t / close_t-1)
        daily_range                      — (high - low) / close
        volume_ma_20                     — 20-day rolling mean of volume
        volume_ratio                     — volume / volume_ma_20
        data_quality_flag                — True if any intervention applied
    """

    # Columns we expect after flattening yfinance MultiIndex output
    REQUIRED_RAW_COLUMNS = {'close', 'high', 'low', 'open', 'volume'}

    def clean(self, df: pd.DataFrame, ticker: str) -> pd.DataFrame:
        """
        Full cleaning pipeline. Call this and only this from outside.
        Parameters:
            df:     Raw DataFrame from MarketDataFetcher.fetch_single()
            ticker: Stock symbol string, used for logging only.
        Returns: Cleaned, validated DataFrame with all required derived columns.
        Raises:
            DataQualityError: if validation fails after cleaning.
            ValueError:       if input is None or empty.
        """
        if df is None or df.empty:
            raise ValueError(
                f"Cannot clean empty or None DataFrame for ticker '{ticker}'"
            )

        logger.info(f"[{ticker}] Starting cleaning pipeline — {len(df)} rows")
## f"string allows us to insert the ticker and row count into the log message for better traceability

        # Never mutate the caller's DataFrame(mutate - change in place)
        df = df.copy()

        # Steps run in dependency order — do not reorder
        df = self._flatten_multiindex_columns(df, ticker)
        df = self._fix_index(df, ticker)
        df = self._initialise_quality_flag(df)
        df = self._handle_missing_values(df, ticker)
        df = self._validate_price_relationships(df, ticker)
        df = self._add_adj_close_column(df)
        df = self._compute_log_returns(df, ticker)
        df = self._compute_daily_range(df)
        df = self._compute_volume_features(df, ticker)

        report = self.validate(df, ticker)
        logger.info(report.summary())

        if not report.passed:
            raise DataQualityError(
                f"Cleaning pipeline produced invalid data for '{ticker}'. "
                f"Failures: {report.failures}"
            )

        return df

    # ── Step 1 ────────────────────────────────────────────────────────────────

    def _flatten_multiindex_columns(self, df: pd.DataFrame, ticker: str) -> pd.DataFrame:
        """
        yfinance with auto_adjust=True returns a MultiIndex column structure:
            [('Close', 'AAPL'), ('High', 'AAPL'), ..., ('ticker', '')]

        This method flattens to simple lowercase names:
            ['close', 'high', 'low', 'open', 'volume', 'ticker']

        Why take only level 0 (price type) and drop level 1 (ticker)?
        Because we are cleaning one ticker at a time. The ticker name
        in level 1 is redundant — we already have it as a parameter.
        """
        if isinstance(df.columns, pd.MultiIndex): #checks whether if it has multiindex or not
            # Take the price-type level (level 0), discard ticker level (level 1)
            df.columns = [col[0] for col in df.columns]
            logger.debug(f"[{ticker}] Flattened MultiIndex columns")

        # Lowercase and strip whitespace
        df.columns = [str(col).lower().strip() for col in df.columns]
        # We have ticker as a parameter; a column adds noise to the DataFrame
        if 'ticker' in df.columns:
            df = df.drop(columns=['ticker'])

        logger.debug(f"[{ticker}] Columns after flattening: {df.columns.tolist()}")
        return df

    # ── Step 2 ────────────────────────────────────────────────────────────────

    def _fix_index(self, df: pd.DataFrame, ticker: str) -> pd.DataFrame:
        """
        Ensure the index is a proper DatetimeIndex named 'date'.
        yfinance returns a DatetimeIndex by default, but it may be timezone-
        aware (UTC). We strip timezone info for consistency ; PostgreSQL
        DATE columns do not store timezone.
        """
        if not isinstance(df.index, pd.DatetimeIndex):
            df.index = pd.to_datetime(df.index)
            logger.warning(f"[{ticker}] Index was not DatetimeIndex — converted")

        # Remove timezone info if present
        if df.index.tz is not None:
            df.index = df.index.tz_localize(None) ## removes timezone label

        df.index.name = 'date'
        return df

    # ── Step 3 ────────────────────────────────────────────────────────────────

    def _initialise_quality_flag(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Add data_quality_flag column, initialised to False for all rows.
        Set to True on any row where a cleaning intervention is applied.
        This makes data quality visible and queryable — never hidden.
        """
        df['data_quality_flag'] = False
        return df

    # ── Step 4 ────────────────────────────────────────────────────────────────

    def _handle_missing_values(
        self, df: pd.DataFrame, ticker: str
    ) -> pd.DataFrame:
        """
        Handle missing values according to three distinct cases defined
        in the project specification:

        Case 1 — Gap on a market holiday:
            Not a data error. Do not fill. Do not flag.
            These are legitimately absent trading days.
            We do not detect these here — the index simply won't have
            those dates, which is correct.

        Case 2 — Gap on a regular trading day (data error):
            Forward-fill using the last known price.
            Flag the row with data_quality_flag = True.
            Log a warning with row count.
            Why forward-fill and not interpolate?
            Interpolation invents a price that never traded.
            Forward-fill uses the last real price — the most honest
            available estimate when no trade occurred.

        Case 3 — Missing at series start or end (listing/delisting):
            Flag and log. Forward-fill start gaps with first valid value.
            Log a specific warning distinguishing this from Case 2.

        Volume is handled separately:
            Missing volume means no trades recorded — fill with 0.
        """
        price_cols = [c for c in ['open', 'high', 'low', 'close']
                      if c in df.columns]

        for col in price_cols:
            missing_mask = df[col].isna()
            if not missing_mask.any():
                continue

            total_missing = missing_mask.sum()

            # Detect Case 3: missing at start or end of series
            first_valid = df[col].first_valid_index() ##returns date 
            last_valid = df[col].last_valid_index()

            leading = missing_mask[:first_valid].sum() if first_valid else 0 #slicing of list logic here
            trailing = missing_mask[last_valid:].sum() - 1 if last_valid else 0
            interior = total_missing - leading - trailing

            if leading > 0:
                logger.warning(
                    f"[{ticker}] '{col}': {leading} missing values at series "
                    f"START — possible new listing. Backfilling with first "
                    f"valid value."
                )
                df[col] = df[col].bfill()

            if trailing > 0:
                logger.warning(
                    f"[{ticker}] '{col}': {trailing} missing values at series "
                    f"END — possible delisting. Forward-filling and flagging rows."
                )
                trailing_mask = missing_mask[last_valid:].copy()
                trailing_mask.iloc[0] = False
                df.loc[trailing_mask, 'data_quality_flag'] = True

            if interior > 0:
                logger.warning(
                    f"[{ticker}] '{col}': {interior} interior missing values "
                    f"(Case 2 — data error). Forward-filling and flagging rows."
                )

            # Apply forward-fill for all remaining NaNs (Cases 2 and 3 trailing)
            still_missing = df[col].isna()
            df.loc[still_missing, 'data_quality_flag'] = True
            df[col] = df[col].ffill()

        # Volume: missing means no trades — fill with 0, flag the row
        if 'volume' in df.columns and df['volume'].isna().any(): #method chaining
            missing_vol = df['volume'].isna()
            logger.warning(
                f"[{ticker}] volume: {missing_vol.sum()} missing values — "
                f"filling with 0 and flagging rows"
            )
            df.loc[missing_vol, 'data_quality_flag'] = True
            df['volume'] = df['volume'].fillna(0)

        return df

    # ── Step 5 ────────────────────────────────────────────────────────────────

    def _validate_price_relationships(self, df: pd.DataFrame, ticker: str) -> pd.DataFrame:
        """
        Check that OHLCV price relationships are logically consistent:
            high >= close >= low >= 0
        Rows that violate this are data errors from the source.
        We flag them but do NOT correct them ; correcting would involve
        guessing, which is worse than transparent flagging.
        """
        required = {'high', 'close', 'low'}
        if not required.issubset(df.columns):
            logger.warning(
                f"[{ticker}] Cannot validate price relationships — "
                f"missing columns: {required - set(df.columns)}" #know what is missing
            )
            return df

        invalid_mask = (
            (df['high'] < df['close']) |
            (df['close'] < df['low']) |
            (df['low'] < 0)
        )

        if invalid_mask.any():
            count = invalid_mask.sum()
            logger.warning(
                f"[{ticker}] {count} rows with invalid price relationships "
                f"(high < close, or close < low, or low < 0). "
                f"Flagging rows — NOT correcting."
            )
            df.loc[invalid_mask, 'data_quality_flag'] = True

        return df

    # ── Step 6 ────────────────────────────────────────────────────────────────
                        ####FINAL CHECK IN THE END TO SEE IF THIS IS NEEDED """"""""

    def _add_adj_close_column(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        When yfinance runs with auto_adjust=True, the 'close' column already
        contains the adjusted close price. There is no separate 'Adj Close'.

        I explicitly created 'adj_close' as an alias for 'close' to:
        1. Match my database schema which has an adj_close column
        2. Make it unambiguous in downstream code which price is adjusted
        3. Signal to anyone reading the code that I know the difference

        The original 'close' column is kept — it IS the adjusted close.
        This duplication is intentional and documented.
        """
        df['adj_close'] = df['close']
        return df

    # ── Step 7 ────────────────────────────────────────────────────────────────

    def _compute_log_returns(
        self, df: pd.DataFrame, ticker: str
    ) -> pd.DataFrame:
        """
        Compute daily log returns: ln(close_t / close_t-1)

        Simple returns answer: how much money did I make or lose?
        Log returns answer: how is this stock behaving?
        This project only asks the second question — statistical analysis,
        volatility detection, ML features. Log returns are the right tool.

        Simple return = (P_t - P_{t-1}) / P_{t-1}
        Log return    = ln(P_t / P_{t-1})

        Three reasons log returns are used here:

        1. Additivity: log returns sum across time periods correctly.
           To combine simple returns across multiple days you must multiply,
           not add: (1.02)(1.03)(0.99). Log returns can simply be summed,
           making multi-day return windows cleaner to compute as ML features.

        2. Approximate normality: log returns are closer to a normal
           distribution than simple returns. The ADF stationarity test and
           hypothesis tests in Phase 2 assume approximately normal data.
           Using simple returns would weaken those results statistically.

        3. Industry standard for volatility: volatility is defined as the
           standard deviation of log returns. This is the formula used in
           options pricing, risk management, and quantitative research.
           Deviating from it makes results incomparable with the literature.

        First row will always be NaN — there is no previous day.
        This is correct and expected. Do not fill it.
        """
        if 'close' not in df.columns:
            logger.error(f"[{ticker}] Cannot compute log returns — 'close' missing")
            return df

        df['log_return'] = np.log(df['close'] / df['close'].shift(1))

        # Verify: should have exactly 1 NaN (first row)
        null_count = df['log_return'].isna().sum()
        if null_count > 1:
            logger.warning(
                f"[{ticker}] {null_count} NaN values in log_return "
                f"(expected 1). Likely caused by missing close prices "
                f"that were not properly forward-filled."
            )

        return df

    # ── Step 8 ────────────────────────────────────────────────────────────────

    def _compute_daily_range(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Normalised intraday price range:
            daily_range = (high - low) / close

        Why divide by close?
        A $5 swing on a $10 stock is 50% intraday movement.
        A $5 swing on a $500 stock is 1% intraday movement.
        Without normalisation, these look identical in raw terms.
        Dividing by close makes ranges comparable across stocks and time.

        This feeds into the volatility and anomaly detection in Phase 2.
        """
        if not {'high', 'low', 'close'}.issubset(df.columns):
            return df

        df['daily_range'] = (df['high'] - df['low']) / df['close']
        return df

    # ── Step 9 ────────────────────────────────────────────────────────────────

    def _compute_volume_features(
        self, df: pd.DataFrame, ticker: str
    ) -> pd.DataFrame:
        """
        Compute two volume-based features:

        volume_ma_20:
            20-day rolling mean of volume.
            Establishes what 'normal' trading activity looks like
            for this specific stock.
            First 19 rows will be NaN — this is correct.
            We need 20 data points to compute a 20-day average.

        volume_ratio:
            volume / volume_ma_20
            Answers: is today's trading activity unusual?
            Ratio of 1.0 = exactly average
            Ratio of 2.5 = 2.5x normal volume — significant
            Ratio of 0.3 = unusually quiet day

            Used in Phase 2 for volume anomaly detection.
            Used as a feature in Phase 3 ML model.

        Why 20 days?
            20 trading days ≈ 1 calendar month.
            Standard window in financial analysis for short-term
            moving averages. Long enough to smooth noise,
            short enough to be responsive to regime changes.
        """
        if 'volume' not in df.columns:
            logger.warning(f"[{ticker}] Cannot compute volume features — 'volume' missing")
            return df

        df['volume_ma_20'] = (
            df['volume']
            .rolling(window=20, min_periods=20)
            .mean()
        )

        # Avoid division by zero — should not happen with real data
        # but guarding explicitly is professional practice
        df['volume_ratio'] = np.where(
            df['volume_ma_20'] > 0,
            df['volume'] / df['volume_ma_20'],
            np.nan
        )

        return df

    # ── Validation ────────────────────────────────────────────────────────────

    def validate(self, df: pd.DataFrame, ticker: str) -> QualityReport:
        """
        Run all quality checks on cleaned data.
        Returns a QualityReport — does NOT raise exceptions.
        The clean() method decides what to do with the report.

        Separating validation from error-raising allows:
        - Testing validation independently
        - Using validate() as a standalone audit tool
        - Distinguishing 'check failed' from 'pipeline crashed'
        """
        failures = []
        warnings = []

        # ── Check 1: Required columns present ─────────────────────────────
        required_cols = {
            'open', 'high', 'low', 'close', 'adj_close', 'volume',
            'log_return', 'daily_range', 'volume_ma_20',
            'volume_ratio', 'data_quality_flag'
        }
        missing = required_cols - set(df.columns)
        if missing:
            failures.append(f"Missing required columns: {sorted(missing)}")

        # ── Check 2: DatetimeIndex ─────────────────────────────────────────
        if not isinstance(df.index, pd.DatetimeIndex):
            failures.append("Index is not a DatetimeIndex")

        # ── Check 3: Index named correctly ────────────────────────────────
        if df.index.name != 'date':
            warnings.append(f"Index name is '{df.index.name}', expected 'date'")

        # ── Check 4: No timezone on index ─────────────────────────────────
        if isinstance(df.index, pd.DatetimeIndex) and df.index.tz is not None:
            failures.append("DatetimeIndex is timezone-aware — must be tz-naive")

        # ── Check 5: All prices positive ──────────────────────────────────
        for col in ['open', 'high', 'low', 'close', 'adj_close']:
            if col in df.columns and (df[col] <= 0).any():
                failures.append(f"Non-positive values in '{col}'")

        # ── Check 6: Price relationship integrity ─────────────────────────
        if {'high', 'close', 'low'}.issubset(df.columns):
            bad = (
                (df['high'] < df['close']) |
                (df['close'] < df['low']) |
                (df['low'] < 0)
            )
            if bad.any():
                warnings.append(
                    f"{bad.sum()} rows violate high >= close >= low >= 0"
                )

        # ── Check 7: log_return NaN only on first row ─────────────────────
        if 'log_return' in df.columns:
            null_returns = df['log_return'].isna().sum()
            if null_returns > 1:
                failures.append(
                    f"log_return has {null_returns} NaN values — "
                    f"expected exactly 1 (first row)"
                )

        # ── Check 8: adj_close matches close ──────────────────────────────
        if {'close', 'adj_close'}.issubset(df.columns):
            if not df['close'].equals(df['adj_close']):
                failures.append(
                    "adj_close does not match close — "
                    "these should be identical (both adjusted)"
                )

        # ── Check 9: volume non-negative ──────────────────────────────────
        if 'volume' in df.columns and (df['volume'] < 0).any():
            failures.append("Negative values found in 'volume'")

        # ── Check 10: No duplicate dates ──────────────────────────────────
        if df.index.duplicated().any():
            failures.append(
                f"{df.index.duplicated().sum()} duplicate dates in index"
            )

        # ── Check 11: Minimum row count ───────────────────────────────────
        if len(df) < 20:
            failures.append(
                f"Only {len(df)} rows — need at least 20 for "
                f"volume_ma_20 to produce any valid values"
            )

        return QualityReport(
            ticker=ticker,
            passed=len(failures) == 0,
            total_rows=len(df),
            quality_flagged_rows=int(df['data_quality_flag'].sum())
            if 'data_quality_flag' in df.columns else -1,
            failures=failures,
            warnings=warnings
        )