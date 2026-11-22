"""Entry point for Streamlit Community Cloud (its default main file name).
Runs the dashboard in dashboard/app.py. Locally you can still use: streamlit run dashboard/app.py"""
import os
import runpy

runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard", "app.py"), run_name="__main__")
