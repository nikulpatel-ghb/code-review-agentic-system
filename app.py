"""Streamlit ASGI launcher with short-lived report download routes."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

import streamlit as st

from code_review_agent.downloads import REPORT_ROUTES

app = st.App(str(Path(__file__).resolve().parent / "review_ui.py"), routes=REPORT_ROUTES)
