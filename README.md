# Confluence Archive Viewer

A Streamlit web interface for exporting Confluence pages to S3-compatible
storage (SeaweedFS) or a local directory, and browsing previously archived
versions from either destination. The UI communicates only with the Confluence
exporter API; the API manages connections to Confluence and the storage backends.

## Table of contents

- [What the application does](#what-the-application-does)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [User guide](#user-guide)
  - [Service status checks](#1-service-status-checks)
  - [Exporting pages](#2-exporting-pages)
  - [Browsing the archive](#3-browsing-the-archive)
  - [Exporting spaces](#4-exporting-spaces)
- [Archive data loading and caching](#archive-data-loading-and-caching)
- [How exporting works](#how-exporting-works)
- [Troubleshooting](#troubleshooting)
- [Components and API](#components-and-api)

## What the application does

- Exports one or more Confluence pages to the configured S3 bucket or local
  archive directory.
- In recursive mode, displays the page tree and lets you choose which pages to
  export.
- Shows export progress and a separate result for each page.
- Lists archived pages from both destinations, supports hierarchy navigation,
  and displays historical versions.
- Converts Confluence storage format to sanitized HTML before rendering it.
- Opens archived attachments through temporary URLs provided by the API.

The application does not connect directly to Confluence or S3 and does not provide
delete operations. It writes to the archive only when a user explicitly starts an
export.

## Quick start

### Windows (PowerShell)

From the repository directory:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` with the API address, bucket name, and API-visible local directory
(see [Configuration](#configuration)),
then start the application.

> **Tip:** Streamlit shows a newsletter/email prompt on first launch. To skip it,
> set `STREAMLIT_BROWSER_GATHER_USAGE_STATS=false` before running:

```powershell
$env:STREAMLIT_BROWSER_GATHER_USAGE_STATS="false"
streamlit run archive_viewer.py
```

Open the URL printed in the terminal, usually
[http://localhost:8501](http://localhost:8501). Stop the server with `Ctrl+C`;
leave the virtual environment with `deactivate`.

### Linux, WSL, or macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env`, then run:

```bash
export STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
streamlit run archive_viewer.py
```

The supplied Docker image uses Python 3.14. The UI dependencies require Streamlit
1.52 or later.

### Docker Compose

Compose starts two UI instances, each with its own configuration file:
`.env.1` and `.env.2`. If the files do not exist, create them from the example;
keep existing files if they already contain the correct settings:

```powershell
if (!(Test-Path .env.1)) { Copy-Item .env.example .env.1 }
if (!(Test-Path .env.2)) { Copy-Item .env.example .env.2 }
```

On Linux/macOS:

```bash
test -f .env.1 || cp .env.example .env.1
test -f .env.2 || cp .env.example .env.2
```

Start and check the services:

```shell
docker compose up --build -d
docker compose ps
```

- UI 1: [http://localhost:8081](http://localhost:8081)
- UI 2: [http://localhost:8082](http://localhost:8082)

Follow the logs for one instance:

```shell
docker compose logs -f ui1
```

Stop the instances with `docker compose down`. The UI image is based on
`python:3.14-slim`.

> **Important:** From inside a container, `EXPORTER_ENDPOINT` must point to an
> address reachable from the container's network. `localhost` refers to that
> container, not necessarily the host machine or another Docker service.

## Configuration

The application reads environment variables at startup. When run locally,
`python-dotenv` loads them from `.env`. Compose reads `.env.1` and `.env.2`
separately.

| Variable | Required | Description |
|---|---:|---|
| `EXPORTER_ENDPOINT` | Yes | Base URL of the exporter API, for example `http://localhost:8000` if the API runs on the same machine and is reachable there. Do not include a trailing slash. |
| `S3_BUCKET` | Yes | Name of the bucket that contains the archive and receives exports. |
| `LOCAL_DIRECTORY` | Yes | Path of the local archive directory used by the exporter API for checks, browsing, and exports. The UI sends it to the API as the `local_directory_path` parameter. |

Example local environment file:

```dotenv
EXPORTER_ENDPOINT=http://localhost:8000
S3_BUCKET=confluence-archive
LOCAL_DIRECTORY=./data
```

The UI does not require Confluence or S3 credentials; those are configured for the
exporter API. The destination shown in the export form is read-only and displays
either `S3_BUCKET` or the configured `LOCAL_DIRECTORY`. Local checks, browsing,
and exports send that path to the API as the `local_directory_path` parameter.
The UI and the exporter API must agree on a directory that the API can access.
When using Docker Compose, bind-mount that directory into the API container so
local archives persist.

`.env`, `.env.*`, and the virtual environment are ignored by Git. Do not put
tokens or secrets in `.env.example`.

## User guide

Once per browser session, the UI:

1. checks the availability of Confluence, S3, the configured bucket, and the
   local archive directory from `LOCAL_DIRECTORY`;
2. preloads object listings, hierarchy, and page inventory for **every**
   available archive through the API;
3. displays the export panel and a single archive browser driven by the
   destination selector at the top of the page.

If one destination is unavailable, its archive browser shows an explanatory
message and exports to it are disabled, while the other destination remains
fully usable.

### 1. Service status checks

Four status indicators appear at the top:

| Indicator | What it checks |
|---|---|
| **Confluence** | Can the exporter API communicate with Confluence? |
| **S3** | Is the exporter's S3 integration available? |
| **Bucket Name** | Can the exporter access the configured bucket? |
| **Local Archive** | Does the selected local archive directory exist, and can its files be listed? |

`Ready` means the check succeeded. `Not Ready` means the corresponding operation
is unavailable; hover over the indicator to see the error detail. A failed
destination check disables exports to that destination and its archive browser,
without disabling the other destination. The page-preparation button requires
Confluence to be available.

### 2. Exporting pages

Exporting has two stages: prepare the page list, then confirm the export.
**Load pages** does not write to the archive; it checks the requested page and, in
recursive mode, loads its tree from Confluence.

#### Prepare the export

The **Export Confluence page** panel is expanded by default. Use `▲` to
collapse it when you need more room.

1. Choose the destination with the **Export / archive destination** selector at
   the top of the page. The same selector controls the export and the archive
   browser; `Local` is the default.
2. The read-only destination field shows `S3_BUCKET` or the configured
   `LOCAL_DIRECTORY`, depending on the selection.
3. Enter the **Confluence page ID**. Use the page's numeric ID, not its title or
   full URL.
4. Choose **Recursive**:
   - `False` (default): prepare only the requested page.
   - `True`: load the root page and all of its descendants.
5. To apply a time boundary, check **Filter by start timestamp** and/or
   **Filter by end timestamp**, then fill in the enabled datetime field.
6. Click **Load pages**.

If the page ID does not exist or the API cannot load the tree, the UI displays an
error and does not start the export. In recursive mode, the resulting list
contains the root page and its descendants. All pages are checked by default;
uncheck any pages you do not want to export. The selection list scrolls after
roughly 15 rows, so large hierarchies do not grow the page indefinitely.

In `False` mode, the UI shows only the requested page. It is checked and disabled,
so it cannot be removed from the export.

#### Time-range options

- The boundaries are **inclusive**: versions at the exact start and end times are
  included.
- Values without a timezone are interpreted as **UTC**.
- You can use only a start boundary, only an end boundary, or both.
- If both values are provided, the start must be less than or equal to the end.
- If you check a boundary but leave its field empty, that boundary is not sent.
- The API filters page versions and, when present, attachment and comment
  versions. A page with no versions in the requested interval may be reported as
  failed.

After changing the page ID, the `Recursive` option, or the time boundaries, click
**Load pages** again to rebuild the plan and selection list. Reloading the plan
checks all pages found in the tree again.

#### Confirm and monitor the export

1. Check the number of selected pages and destination shown on the export
   button.
2. Click the button to start the export.
3. Pages are exported **sequentially**, with one API call per page. The status area
   shows the current page and progress, for example, “Completed N of M page
   exports”.
4. When the export finishes, the UI shows the total number of successfully
   archived pages and, if nonzero, the number of failed pages. A metrics row
   summarizes the total working time, pages, versions, attachments, and
   comments. The results table includes, per page: title, ID, status, working
   time, versions exported, attachments exported, comments exported, and API
   detail.

Each page is sent individually with `recursive=False`, even when the selection
comes from a recursive tree. This ensures the export matches the selected pages
and avoids duplicate recursive exports.

After the export finishes, the UI invalidates all cached archive state and
reruns, so the service checks and both archive inventories are fetched again and
the new page structure is displayed. No additional refresh button is needed.

> **Duration:** The time required depends on the number of pages, their history,
> and their attachments. Exports are sequential, and each API call can take up to
> 10 minutes. For a large hierarchy, export smaller batches by unchecking
> unneeded pages.

### 3. Browsing the archive

The **Export / archive destination** selector at the top of the page controls
which archive is browsed. `Local` is the default. Both archives are preloaded
once per browser session, so switching destinations is instant and does not call
the API again. The S3 view reads from the configured bucket, while Local reads
from the configured `LOCAL_DIRECTORY` through the `local_directory_path` API
parameter. If the selected destination is not ready, the UI shows an explanatory
message.

#### The tree on the left

- `Pages (N)` shows the number of pages for which archived versions were found.
- **Search pages** filters the tree dynamically by title (case-insensitive
  substring match). Filtering happens in memory, without API calls; Streamlit
  applies the filter on Enter or when the field loses focus.
- Click a page title to select it and display its content in the right panel.
- `▶` expands a page's children; `▼` collapses them. Expanding and collapsing
  only shows or hides children that are already loaded; no API call is made.
- The `•` marker indicates a page with no available archived children.
- The page tree pane scrolls after roughly 20 rows, so large hierarchies stay
  compact.
- Children are indented. For titles wider than the pane, use horizontal scrolling;
  the full title remains on one line.
- A page that exists in the archive listing but is missing from the saved
  hierarchy is shown as a separate item.

The tree reflects the hierarchy saved by the exporter in the selected
destination's `export_state.json`; it is not a live query of the entire
Confluence space. Only pages with archived versions are displayed.

#### Content on the right

- Select a version from the **Version** menu; newer versions appear first.
- The caption below the title shows the number of archived versions,
  attachments, and comments for the selected page.
- Content is rendered from Confluence storage format. Check **Raw** to display
  the complete archived JSON for the selected version instead of the rendered
  document; leave it unchecked for the normal view.
- Internal links to archived pages open the corresponding page in the UI.
- Available attachments open through temporary URLs generated by the exporter.
- Comments below the page include footer comments and unresolved inline comments.
  Resolved inline comments are not displayed.
- If a version is empty, the UI indicates this and may show which other versions
  of the page contain text.

The HTML transformation allows only approved tags, attributes, and URL schemes.
Some complex Confluence macros may render differently than they do in Confluence;
the **Raw** view helps verify the stored content.

### 4. Exporting spaces

The **Export Confluence space** panel sits below the page export panel and is
expanded by default. It exports a space's homepage subtree recursively; there is
no `Recursive` option because space exports always recurse.

1. Choose the destination with the **Export / archive destination** selector at
   the top of the page. The read-only field shows `S3_BUCKET` or the configured
   `LOCAL_DIRECTORY`.
2. Optionally check **All spaces**. This disables the **Space name** field.
3. Click **Load spaces**:
   - with **All spaces** checked, the UI lists every accessible space;
   - otherwise, it loads the single space named in **Space name**.
   Each listed space shows its key and page count. The count is computed from
   the space's real page tree, so it matches the pages that will be exported
   (the statistics endpoint can under-report for some spaces). All loaded spaces
   are selected by default; uncheck any you do not want to export. The list
   scrolls when it is long.
4. Click the export button. Spaces are exported **sequentially**, and the pages
   inside each space are exported one by one. Each space gets its own progress
   bar that advances page by page from `1/N` to `N/N`, then resets for the next
   space's own page count.
5. When the export finishes, a metrics row summarizes total time, spaces, pages,
   versions, attachments, and comments. The results table contains one row per
   space with key, status (`Exported`, `Partial`, or `Failed`), archived and
   failed pages, versions, attachments, comments, working time, and error
   detail.

Space exports load each space's page tree and call the exporter's
`/export/page/{page_id}/s3` or `/export/page/{page_id}/local` endpoint for every
page (non-recursive). This keeps the space grouping while providing real
page-level progress. After the run completes, the UI invalidates its session
cache and reruns, so both archive inventories reflect the new content.

## Archive data loading and caching

The UI loads data into the Streamlit session state once per browser session:

- service status checks;
- object listings, hierarchy, and page inventory for both destinations
  (whichever are available);
- page version JSON, comments, and attachment indexes as pages are opened.

Expanding or collapsing the tree, selecting a page, switching destinations, and
filtering with **Search pages** only read from this session cache; they do not
call the API again. A new browser session starts fresh and reloads the data.
After an export, the UI invalidates the cache and reruns, so the service checks
and both archive inventories are fetched again.

## How exporting works

```text
Browser
  └─ Streamlit UI
       └─ Confluence exporter API
            ├─ Confluence (page details and tree)
            ├─ S3-compatible storage (versions, attachments, comments)
            └─ Local archive directory (versions, attachments, comments)
```

The UI uses exporter endpoints to check services, load a page or tree, read the
archive, and export pages. Credentials and external connections remain the
responsibility of the API. An export updates the archive and export state; when
the operation completes, the UI invalidates its session cache and reruns so the
service checks and both archive inventories are fetched again.

A recursive export started from the UI is not a single recursive request to the
exporter. The UI retrieves the page list, lets the user filter it with checkboxes,
and then sends one individual request for every page that remains selected.

## Troubleshooting

| Symptom | What to check |
|---|---|
| One or more indicators show `Not Ready` | Check that the exporter is running, that `EXPORTER_ENDPOINT` is reachable from the UI, and that the exporter can reach the selected service or archive directory. The indicator tooltip contains the error detail. |
| The bucket is unavailable | Check `S3_BUCKET`, that the bucket exists, and the exporter's S3 configuration. In Compose, check the variable in the environment file for the instance in use. |
| Local Archive is unavailable | Check that `LOCAL_DIRECTORY` points to a directory that exists and is readable and writable on the API host. In Compose, check the variable in the environment file for the instance in use. |
| **Load pages** shows an error | Confirm that the Confluence page ID is correct and that the API can access the page. For `Recursive=True`, also check the API's page-tree endpoint. |
| A page fails but the remaining pages continue | Check the details column in the results table. The API reports errors per page; for example, the page may have no versions in the requested interval. |
| No pages appear in an archive | Confirm that the export completed and that the correct S3 bucket or local `LOCAL_DIRECTORY` archive is selected. The UI invalidates its cache and reloads both inventories after an export. |
| A title in the tree appears clipped | Use horizontal scrolling in the tree pane. |
| The Docker container does not become healthy | The health check tests the local Streamlit endpoint, bucket access, and local archive access through the API. Check logs with `docker compose logs -f ui1` or `docker compose logs -f ui2`. |

## Components and API

- `archive_viewer.py` — Streamlit interface, export selection, progress, and
  archive browser.
- `exporter_client.py` — HTTP client for the exporter API.
- `confluence_html.py` — Confluence HTML transformation and sanitization.
- `healthcheck.py` — Health check for the UI image/container.
- `Dockerfile` — UI image based on Python 3.14.
- `docker-compose.yml` — Two UI instances on ports 8081 and 8082.

For complete endpoint documentation and behavior, refer to the OpenAPI
documentation exposed by the Confluence exporter API.
