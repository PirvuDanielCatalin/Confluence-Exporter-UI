if (-not (Test-Path -Path .venv)) {
    # Create a virtual environment if it doesn't exist
    python -m venv .venv
}

# Activate the virtual environment
.venv\Scripts\Activate.ps1

# Upgrade pip to the latest version
python -m pip install --upgrade pip

# Install the required packages from requirements.txt
pip install -r requirements.txt

# Set the environment variable to disable Streamlit usage stats
$env:STREAMLIT_BROWSER_GATHER_USAGE_STATS="false"

# Run the Streamlit application
streamlit run archive_viewer.py
