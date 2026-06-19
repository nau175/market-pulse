import pandas as pd
import numpy as np
import logging
from typing import Optional, List
from contextlib import contextmanager
from sqlalchemy import create_engine, text
from dotenv import load_dotenv
import os
import psycopg2
from psycopg2.extras import execute_values

load_dotenv()
logger = logging.getLogger(__name__)


class DatabaseConnectionError(Exception):
    """Raised when the database cannot be reached."""
    pass


class StorageLayer:
    """
    Handles all PostgreSQL read/write operations for the project.

    Single responsibility: move data between DataFrames and the database.
    Does NOT fetch from APIs — that is fetcher.py.
    Does NOT clean data — that is cleaner.py.

    Uses two database libraries:
    - SQLAlchemy: for reading data into DataFrames (pd.read_sql)
    - psycopg2: for writing data with upsert logic (ON CONFLICT)

    Why two libraries?
    SQLAlchemy's to_sql() does not support upsert natively.
    psycopg2 gives us raw SQL control for the INSERT ... ON CONFLICT
    pattern, which is essential to prevent duplicate rows.
    For reads, SQLAlchemy + pandas is cleaner and faster.
    """

    def __init__(self):
        """
        Load database credentials from .env file.
        Does NOT open a connection yet — connections are opened
        per-operation using context managers and closed immediately after.

        Why not keep one connection open?
        Long-lived connections can go stale, time out, or hold locks
        that block other operations. Opening per-operation and closing
        immediately is safer and is standard practice in production systems.
        """
        self.db_host = os.getenv("DB_HOST", "localhost")
        self.db_name = os.getenv("DB_NAME", "market_pulse")
        self.db_user = os.getenv("DB_USER", "market_user")
        self.db_password = os.getenv("DB_PASSWORD")
        self.db_port = os.getenv("DB_PORT", "5432")

        if not self.db_password:
            raise DatabaseConnectionError(
                "DB_PASSWORD not found in environment. "
                "Check your .env file."
            )

        # SQLAlchemy connection string — used for reads
        self.engine = create_engine(
            f"postgresql://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @contextmanager
    def _get_connection(self):
        """
        Context manager for psycopg2 connections.
        Opens a connection, yields it, commits on success,
        rolls back on error, and ALWAYS closes the connection.

        Usage:
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(...)

        Why a context manager?
        If your code crashes between opening and closing a connection,
        the connection stays open forever (a "connection leak").
        A context manager guarantees the connection closes even if
        an error occurs — the 'finally' block always runs.
        """
        conn = None
        try:
            conn = psycopg2.connect(
                host=self.db_host,
                database=self.db_name,
                user=self.db_user,
                password=self.db_password,
                port=self.db_port
            )
            yield conn
            conn.commit()
        except Exception as e:
            if conn is not None:
                conn.rollback() ##if it is none python would crash with completely different error
            logger.error(f"Database error: {e}")
            raise
        finally:
            if conn is not None:
                conn.close()

    # ── Schema Creation ───────────────────────────────────────────────────

    def create_tables(self):
        """
        Create all project tables if they don't already exist.
        Safe to run multiple times — IF NOT EXISTS means it does nothing
        if the table already exists.

        Call this once at the start of your pipeline, before any reads/writes.

        Three tables:
        - market_data: daily OHLCV + derived columns (Phase 1)
        - volatility_regimes: regime classifications (Phase 2)
        - ml_predictions: model outputs (Phase 3)
        """
        sql_statements = [
            # ── Table 1: market_data ──────────────────────────────────
            """
            CREATE TABLE IF NOT EXISTS market_data (
                id SERIAL PRIMARY KEY,
                ticker VARCHAR(10) NOT NULL,
                date DATE NOT NULL,
                open DECIMAL(12, 4),
                high DECIMAL(12, 4),
                low DECIMAL(12, 4),
                close DECIMAL(12, 4),
                adj_close DECIMAL(12, 4),
                volume BIGINT, 
                log_return DECIMAL(10, 6),
                daily_range DECIMAL(10, 6),
                volume_ma_20 DECIMAL(16, 4),
                volume_ratio DECIMAL(10, 4),
                data_quality_flag BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ticker, date)
            )
            """,
            # Index for fast queries filtering by ticker and date range.
            # Without this, every query scans every row in the table.
            # With this, PostgreSQL jumps directly to the right rows.
            """
            CREATE INDEX IF NOT EXISTS idx_market_data_ticker_date
            ON market_data(ticker, date)
            """,

            # ── Table 2: volatility_regimes (used in Phase 2) ────────
            """
            CREATE TABLE IF NOT EXISTS volatility_regimes (
                id SERIAL PRIMARY KEY,
                ticker VARCHAR(10) NOT NULL,
                date DATE NOT NULL,
                realized_vol_20d DECIMAL(10, 6),
                regime VARCHAR(10),
                regime_confidence DECIMAL(5, 4),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ticker, date)
            )
            """,

            # ── Table 3: ml_predictions (used in Phase 3) ────────────
            """
            CREATE TABLE IF NOT EXISTS ml_predictions (
                id SERIAL PRIMARY KEY,
                ticker VARCHAR(10) NOT NULL,
                prediction_date DATE NOT NULL,
                predicted_regime VARCHAR(10),
                confidence DECIMAL(5, 4),
                model_version VARCHAR(50),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        ]

        with self._get_connection() as conn:
            with conn.cursor() as cur:
                for sql in sql_statements:
                    cur.execute(sql)

        logger.info("All tables created (or already exist)")

    # ── Writing Data ──────────────────────────────────────────────────────

    def upsert_market_data(
        self, df: pd.DataFrame, ticker: str
    ) -> int:
        """
        Write cleaned market data to the market_data table.
        Uses upsert: insert new rows, update existing rows on conflict.

        Parameters:
            df: Cleaned DataFrame from DataCleaner.clean()
                Must have columns: open, high, low, close, adj_close,
                volume, log_return, daily_range, volume_ma_20,
                volume_ratio, data_quality_flag
                Index must be DatetimeIndex named 'date'
            ticker: Stock symbol string

        Returns:
            Number of rows upserted.

        Why not use pandas df.to_sql()?
        Because to_sql() does not support ON CONFLICT (upsert).
        It either fails on duplicates (if_exists='append') or
        drops the entire table (if_exists='replace'). Neither is
        acceptable. We need surgical upsert — psycopg2 gives us that.
        """
        if df is None or df.empty:
            logger.warning(f"[{ticker}] Empty DataFrame — nothing to upsert")
            return 0

        # Validate required columns exist before touching the database
        required = {
            'open', 'high', 'low', 'close', 'adj_close', 'volume',
            'log_return', 'daily_range', 'volume_ma_20',
            'volume_ratio', 'data_quality_flag'
        }
        missing = required - set(df.columns)
        if missing:
            raise ValueError(
                f"[{ticker}] DataFrame missing required columns: "
                f"{sorted(missing)}"
            )

        # Validate index
        if not isinstance(df.index, pd.DatetimeIndex):
            raise ValueError(
                f"[{ticker}] DataFrame index must be DatetimeIndex, "
                f"got {type(df.index)}"
            )

        # Prepare rows as list of tuples for batch insert
        # Each tuple matches the column order in the INSERT statement
        rows = []
        for date_val, row in df.iterrows():
            rows.append((
                ticker.upper(),
                date_val.date(),  # Convert Timestamp to date for PostgreSQL
                self._to_db_value(row.get('open')),
                self._to_db_value(row.get('high')),
                self._to_db_value(row.get('low')),
                self._to_db_value(row.get('close')),
                self._to_db_value(row.get('adj_close')),
                self._to_db_value(row.get('volume'), as_int=True),
                self._to_db_value(row.get('log_return')),
                self._to_db_value(row.get('daily_range')),
                self._to_db_value(row.get('volume_ma_20')),
                self._to_db_value(row.get('volume_ratio')),
                bool(row.get('data_quality_flag', False)),
            ))

        # The upsert SQL
        # ON CONFLICT (ticker, date) triggers when a row with the same
        # ticker+date already exists. DO UPDATE SET replaces the old values
        # with the new ones. EXCLUDED refers to the row that was rejected
        # by the conflict — i.e., the new values you tried to insert.
        upsert_sql = """
            INSERT INTO market_data (
                ticker, date, open, high, low, close, adj_close,
                volume, log_return, daily_range, volume_ma_20,
                volume_ratio, data_quality_flag
            )
            VALUES %s
            ON CONFLICT (ticker, date)
            DO UPDATE SET
                open = EXCLUDED.open,
                high = EXCLUDED.high,
                low = EXCLUDED.low,
                close = EXCLUDED.close,
                adj_close = EXCLUDED.adj_close,
                volume = EXCLUDED.volume,
                log_return = EXCLUDED.log_return,
                daily_range = EXCLUDED.daily_range,
                volume_ma_20 = EXCLUDED.volume_ma_20,
                volume_ratio = EXCLUDED.volume_ratio,
                data_quality_flag = EXCLUDED.data_quality_flag,
                updated_at = CURRENT_TIMESTAMP
        """

        with self._get_connection() as conn:
            with conn.cursor() as cur:
                # execute_values is psycopg2's batch insert method
                # Much faster than inserting one row at a time
                # It sends all rows in a single network round-trip
                execute_values(cur, upsert_sql, rows, page_size=500)

        logger.info(
            f"[{ticker}] Upserted {len(rows)} rows to market_data"
        )
        return len(rows)

    # ── Reading Data ──────────────────────────────────────────────────────

    def read_market_data(
        self,
        ticker: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None
    ) -> pd.DataFrame:
        """
        Read market data from database into a DataFrame.

        Parameters:
            ticker: If provided, filter to this ticker only.
                    If None, return all tickers.
            start_date: "YYYY-MM-DD" — include rows from this date.
            end_date: "YYYY-MM-DD" — include rows up to this date.

        Returns:
            DataFrame with DatetimeIndex, all market_data columns.
            Empty DataFrame if no data matches the filters.

        Uses SQLAlchemy engine because pd.read_sql() requires it
        and handles type conversion automatically.
        """
        # Build query dynamically based on which filters are provided
        conditions = []
        params = {}

        if ticker:
            conditions.append("ticker = :ticker")
            params["ticker"] = ticker.upper()

        if start_date:
            conditions.append("date >= :start_date")
            params["start_date"] = start_date

        if end_date:
            conditions.append("date <= :end_date")
            params["end_date"] = end_date

        where_clause = ""
        if conditions:
            where_clause = "WHERE " + " AND ".join(conditions)

        query = text(f"""
            SELECT ticker, date, open, high, low, close, adj_close,
                   volume, log_return, daily_range, volume_ma_20,
                   volume_ratio, data_quality_flag
            FROM market_data
            {where_clause}
            ORDER BY ticker, date
        """)

        df = pd.read_sql(query, self.engine, params=params)

        if df.empty:
            logger.warning(
                f"No data found for ticker={ticker}, "
                f"start={start_date}, end={end_date}"
            )
            return df

        # Convert date column to DatetimeIndex
        df['date'] = pd.to_datetime(df['date'])
        df = df.set_index('date')

        # Convert Decimal types back to float for pandas operations
        # PostgreSQL DECIMAL comes in as Python Decimal objects
        # which pandas can't do math on directly
        numeric_cols = [
            'open', 'high', 'low', 'close', 'adj_close',
            'log_return', 'daily_range', 'volume_ma_20', 'volume_ratio'
        ]
        for col in numeric_cols:
            if col in df.columns:
                df[col] = df[col].astype(float)

        logger.info(
            f"Read {len(df)} rows from market_data "
            f"(ticker={ticker}, start={start_date}, end={end_date})"
        )
        return df
        
###### HEALTH CHECKS ######

    def get_row_counts(self) -> pd.DataFrame:
        """
        Quick summary of how many rows exist per ticker.
        Useful for pipeline health checks.

        Returns DataFrame with columns: ticker, rows, min_date, max_date
        """
        query = text("""
            SELECT ticker,
                   COUNT(*) as rows,
                   MIN(date) as min_date,
                   MAX(date) as max_date
            FROM market_data
            GROUP BY ticker 
            ORDER BY ticker
        """)

        return pd.read_sql(query, self.engine)

    def get_duplicate_check(self) -> pd.DataFrame:
        """
        Check for duplicate ticker+date combinations.
        Should always return an empty DataFrame if upsert is working.
        If this returns rows, something is wrong with the upsert logic.
        """
        query = text("""
            SELECT ticker, date, COUNT(*) as count
            FROM market_data
            GROUP BY ticker, date
            HAVING COUNT(*) > 1
        """)

        return pd.read_sql(query, self.engine)

    def get_null_return_check(self) -> pd.DataFrame:
        """
        Find rows where log_return is NULL after the first date per ticker.
        First date is expected to be NULL (no previous day exists).
        Any other NULL means the cleaning pipeline had a problem.
        """
        query = text("""
            SELECT m.ticker, COUNT(*) as null_count
            FROM market_data m
            WHERE m.log_return IS NULL
              AND m.date > (
                  SELECT MIN(date) FROM market_data
                  WHERE ticker = m.ticker
              )
            GROUP BY m.ticker
        """)

        return pd.read_sql(query, self.engine)

    # ── Table Management ──────────────────────────────────────────────────

    def clear_table(self, table_name: str):
        """
        Delete all rows from a table. Used for testing and resetting.
        Does NOT drop the table — just empties it.

        table_name is validated against a whitelist to prevent
        SQL injection. You should never pass user input directly
        into SQL as a table name.
        """
        allowed_tables = {'market_data', 'volatility_regimes', 'ml_predictions'}

        if table_name not in allowed_tables:
            raise ValueError(
                f"Cannot clear unknown table '{table_name}'. "
                f"Allowed: {allowed_tables}"
            )

        with self._get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(f"DELETE FROM {table_name}")

        logger.info(f"Cleared all rows from '{table_name}'")

    # ── Helpers ────────────────────────────────────────────────────────────

    @staticmethod
    def _to_db_value(value, as_int: bool = False):
        """
        Convert a pandas/numpy value to a Python type safe for PostgreSQL.

        Why this is needed:
        pandas uses numpy types internally (np.float64, np.int64).
        psycopg2 doesn't always know how to send these to PostgreSQL.
        Converting to plain Python float/int/None prevents type errors.

        NaN becomes None — PostgreSQL represents missing values as NULL,
        not NaN. This conversion is critical: inserting NaN into a
        DECIMAL column causes an error.
        """
        if value is None:
            return None
        if isinstance(value, (float, np.floating)):
            if np.isnan(value):
                return None
            return int(value) if as_int else float(value)
        if isinstance(value, (int, np.integer)):
            return int(value)
        if isinstance(value, np.bool_):
            return bool(value)
        return value

    # ── Connection Test ───────────────────────────────────────────────────

    def test_connection(self) -> bool:
        """
        Verify the database is reachable. Returns True/False.
        Call this at pipeline start to fail fast if the database is down.
        """
        try:
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
            logger.info("Database connection verified")
            return True
        except Exception as e:
            logger.error(f"Database connection failed: {e}")
            return False
        