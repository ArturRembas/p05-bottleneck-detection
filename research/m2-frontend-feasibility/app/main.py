"""Unified experimental Streamlit entry point."""

import streamlit as st

st.set_page_config(
    page_title="P05 | Experimental Prototype",
    layout="wide",
)

navigation = st.navigation([
    st.Page(
        "overview.py",
        title="Overview",
        default=True,
    ),
    st.Page(
        "semantic_mapping.py",
        title="Semantic Mapping",
    ),
    st.Page(
        "dashboard.py",
        title="Process Discovery",
    ),
])

navigation.run()
