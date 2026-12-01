#!/usr/bin/env bash
set -euo pipefail

# Create a virtual environment if it doesn't exist
if [ ! -d .venv ]; then
    python3 -m venv .venv
fi

# Activate the virtual environment
source .venv/bin/activate

# Upgrade pip to the latest version
python -m pip install --upgrade pip

# Install the required packages from requirements.txt
pip install -r requirements.txt

# Disable Streamlit usage stats
export STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

# Run the Streamlit application
streamlit run archive_viewer.py

# Display helpful message with the URL
echo ""
echo "========================================"
echo "Streamlit UI is running at: http://localhost:8501"
echo "========================================"