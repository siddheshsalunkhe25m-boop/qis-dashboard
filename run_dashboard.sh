#!/bin/sh
# Open the QIS dashboard in your browser (macOS / Linux).
cd "$(dirname "$0")" && python3 -m streamlit run dashboard/app.py --server.headless false
