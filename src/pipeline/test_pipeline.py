from src.pipeline.fetcher import MarketDataFetcher
import pytest

fetcher = MarketDataFetcher()

def test_fetch_single_valid():
    df = fetcher.fetch_single("AAPL", "2023-01-01", "2024-01-01")
    assert df is not None
    assert len(df) > 0
    assert 'Close' in df.columns

def test_fetch_single_bad_ticker():
    df = fetcher.fetch_single("XYZABC999", "2023-01-01", "2024-01-01")
    assert df is None  # Should return None, not crash

def test_validate_bad_interval():
    with pytest.raises(ValueError):
        fetcher.fetch_single("AAPL", "2023-01-01", "2024-01-01", interval="5m")

def test_validate_dates_reversed():
    with pytest.raises(ValueError):
        fetcher.fetch_single("AAPL", "2024-01-01", "2023-01-01")

def test_print_raw_structure():
    df = fetcher.fetch_single("AAPL", "2023-01-01", "2024-01-01")
    print("\nCOLUMNS:", df.columns.tolist())
    print("COLUMN TYPE:", type(df.columns))
    print("\nHEAD:")
    print(df.head(3))
    print("\nDTYPES:")
    print(df.dtypes)