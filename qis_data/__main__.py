"""Command line:

  python -m qis_data refresh                       # fetch missing/stale companies (live)
  python -m qis_data refresh --symbols TCS INFY --force
  python -m qis_data refresh --max-age-days 30 --no-prices
  python -m qis_data refresh --replay capture.json # offline, from a browser capture
  python -m qis_data export --out exports/
  python -m qis_data status
"""
import argparse
import logging

from . import config
from .pipeline import DataLayer


def main(argv=None):
    ap = argparse.ArgumentParser(prog="qis_data")
    ap.add_argument("--db", default="qis.db")
    ap.add_argument("--universe", default="data/ind_nifty200list.csv")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("refresh", help="fetch missing / stale / failed companies")
    r.add_argument("--symbols", nargs="*")
    r.add_argument("--max-age-days", type=float, default=config.STALE_AFTER_DAYS)
    r.add_argument("--force", action="store_true")
    r.add_argument("--no-prices", action="store_true")
    r.add_argument("--yfinance", action="store_true", help="also try Yahoo daily prices (optional)")
    r.add_argument("--replay", help="capture JSON from tools/capture_screener.js (offline mode)")
    e = sub.add_parser("export")
    e.add_argument("--out", default="exports")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if a.cmd == "refresh":
        dl = DataLayer(a.db, a.universe, replay=a.replay, use_yfinance=a.yfinance)
        res = dl.refresh(a.symbols, a.max_age_days, a.force, prices=not a.no_prices)
        print(f"run {res['run_id']}: {len(res['fetched'])} fetched, ok={res['ok']} "
              f"partial={res['partial']} failed={res['failed']}")
    elif a.cmd == "export":
        for p in DataLayer(a.db, a.universe, replay=None).export(a.out):
            print(p)
    elif a.cmd == "status":
        df = DataLayer(a.db, a.universe).companies()
        print(df[["symbol", "fin_tag", "status", "n_annual_years", "latest_basis",
                  "last_success_at", "error"]].to_string(index=False))


if __name__ == "__main__":
    main()
