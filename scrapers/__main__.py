"""Run all scrapers sequentially. Usage: python -m scrapers"""

from scrapers.common import setup_root_logging
from scrapers.daft_scraper import run as run_daft
from scrapers.myhome_scraper import run as run_myhome

setup_root_logging()

if __name__ == "__main__":
    run_daft()
    run_myhome()
