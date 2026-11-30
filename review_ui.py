"""Streamlit UI script used by the app launcher."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

import streamlit as st

from code_review_agent.dashboard import render_dashboard

st.set_page_config(page_title="N-Code Review Agentic System", page_icon="🔎", layout="wide")
render_dashboard()
