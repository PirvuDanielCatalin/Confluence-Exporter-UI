<p align="center">
  <img src="logo.png" alt="Confluence Archive Viewer Logo" width="120" height="120" />
</p>

<h1 align="center">Confluence Archive Viewer</h1>

<p align="center">
  <strong>Streamlit web interface for browsing and exporting Confluence archives</strong> — a web UI for exporting and browsing Confluence page archives.
</p>

<p align="center">
  <a href="https://github.com/PirvuDanielCatalin/Confluence-Exporter-UI">
    <img alt="GitHub" src="https://img.shields.io/badge/GitHub-PirvuDanielCatalin-3d9b91?style=for-the-badge&logo=github" />
  </a>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.14-3d9b91?style=for-the-badge&logo=python" />
  <img alt="Streamlit" src="https://img.shields.io/badge/Streamlit-1.52-3d9b91?style=for-the-badge&logo=streamlink" />
  <img alt="Docker" src="https://img.shields.io/badge/Docker-✓-3d9b91?style=for-the-badge&logo=docker" />
  <img alt="Tests" src="https://img.shields.io/badge/tests-passing-3d9b91?style=for-the-badge&logo=vitest" />
</p>

---

## ✨ Features

A Streamlit web interface for exporting Confluence pages to S3-compatible storage or a local directory:

- **Page Export**: export one or multiple pages to S3 or local storage
- **Recursive Mode**: display page tree and select which pages to export
- **Progress Tracking**: real-time export progress with per-page details
- **Archive Browser**: navigate archives from both S3 and local destinations
- **Version History**: view and compare historical page versions
- **Attachment Support**: open attachments through generated temporary URLs

> The application connects only to the Confluence exporter API; the API handles Confluence and storage connections.

---

## 🚀 Quick Start

### Local (Linux/macOS/Windows WSL)

```bash
./start.sh
```

Or manually:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
# Edit .env with API address, bucket name, and local directory
export STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
streamlit run archive_viewer.py
```

Access at [http://localhost:8501](http://localhost:8501).

### With Docker Compose

```bash
test -f .env.1 || cp .env.example .env.1
test -f .env.2 || cp .env.example .env.2
docker compose up --build -d
docker compose ps
docker compose logs -f ui1
```

- UI 1: [http://localhost:8081](http://localhost:8081)
- UI 2: [http://localhost:8082](http://localhost:8082)

---

## ⚙️ Configuration

| Variable | Required | Description |
|---|---|---|
| `EXPORTER_ENDPOINT` | ✅ | Base URL of the exporter API (e.g., `http://localhost:8000`) |
| `S3_BUCKET` | ✅ | Name of the bucket containing the archive |
| `LOCAL_DIRECTORY` | ✅ | Path to the local archive directory |

```dotenv
EXPORTER_ENDPOINT=http://localhost:8000
S3_BUCKET=confluence-archive
LOCAL_DIRECTORY=./data
```

---

## 📖 User Guide

### 1. Service Status Checks

Four status indicators verify:
- **Confluence**: Can the API communicate with Confluence?
- **S3**: Is S3 integration available?
- **Bucket**: Can the API access the configured bucket?
- **Local Archive**: Does the local archive directory exist?

### 2. Exporting Pages

1. Choose destination (S3 or Local)
2. Enter Confluence page ID
3. Enable **Recursive** for sub-pages
4. Click **Load pages** to fetch the tree
5. Select pages to export
6. Click export to start

Exports are sequential with per-page progress bars.

### 3. Browse Archive

The **Export / archive destination** selector controls which archive is viewed. Local is default.

---

## 🧪 Testing

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

---

## 🔒 Security Notes

- UI doesn't store credentials — keep them in the API
- Verify the API is running before first launch
- Check logs with `docker compose logs -f ui1` if status shows `Not Ready`

---

## 🐳 CI/CD

GitHub Actions pipeline includes:
- **Tests**: unit tests, flake8, bandit, gitleaks
- **Build**: Docker image with Trivy scan
- **Release**: patch version bump, push to ghcr.io, git tag, GitHub Release

---
