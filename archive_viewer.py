"""On-demand browser and exporter for Confluence pages in SeaweedFS.

Run from the project root:
    python -m streamlit run archive_viewer.py

Requires the exporter API configured through `EXPORTER_ENDPOINT`.
"""

from html import escape
import re
from urllib.parse import quote
from collections import defaultdict

import streamlit as st

from confluence_html import build_document
from exporter_client import (
    LOCAL_DIRECTORY_PATH,
    S3_BUCKET,
    check_bucket,
    check_confluence,
    check_local_directory,
    check_s3,
    export_page,
    list_spaces,
    load_space_details,
    load_archive_hierarchy,
    load_local_archive_hierarchy,
    load_page_title,
    load_page_tree,
    list_archive_keys,
    list_local_archive_keys,
    load_archive_json,
    load_local_archive_json,
    local_attachment_url,
    presigned_attachment_url,
)

st.set_page_config(page_title="Confluence Archive Viewer", layout="wide")


def load_json(key):
    return load_archive_json(key)


def cached_archive_json(loader, key):
    """Fetch an archive JSON object once per session and reuse it."""
    cache = st.session_state.setdefault("archive-json-cache", {})
    cache_key = f"{loader.__name__}:{key}"
    if cache_key not in cache:
        cache[cache_key] = loader(key)
    return cache[cache_key]


def flatten_export_tree(node, depth=0):
    """Return a preorder list of page tree nodes and their depths."""
    flattened = [(node, depth)]
    for child in node["children"]:
        flattened.extend(flatten_export_tree(child, depth + 1))
    return flattened


def cached_space_tree(root_page_id):
    """Load and cache the complete page tree for one space homepage."""
    cache_key = f"space-page-tree-{root_page_id}"
    if cache_key not in st.session_state:
        st.session_state[cache_key] = load_page_tree(root_page_id)
    return st.session_state[cache_key]


def space_page_count(root_page_id, fallback=0):
    """Count exported pages from the space's real page tree.

    The API's statistics endpoint can under-report pages for some spaces, so
    the tree itself is the source of truth. If it cannot be loaded, fall back
    to the count reported by the statistics endpoint.
    """
    if not root_page_id:
        return fallback
    try:
        return len(flatten_export_tree(cached_space_tree(root_page_id)))
    except Exception:  # noqa: BLE001 - fall back to the API-reported count
        return fallback


def versions_with_content(page_id, versions, json_loader=load_json):
    """Return the archived versions of a page that carry a non-empty body."""
    populated = []
    for number in versions:
        try:
            data = json_loader(f"pages/{page_id}/versions/{number}.json")
        except (OSError, ValueError):
            continue
        storage = (data.get("body") or {}).get("storage") or {}
        if storage.get("value"):
            populated.append(number)
    return populated


def load_attachment_index(page_id, archive_keys, json_loader=load_json):
    """Map a casefolded attachment filename to its latest archived object key."""
    prefix = f"pages/{page_id}/attachments/"
    keys = [key for key in archive_keys if key.startswith(prefix)]

    by_attachment = defaultdict(list)
    for key in keys:
        parts = key.split("/")
        if len(parts) >= 5:
            by_attachment[parts[3]].append(key)

    index = {}
    for attachment_id, attachment_keys in by_attachment.items():
        metadata_key = f"pages/{page_id}/attachments/{attachment_id}/metadata.json"
        if metadata_key not in attachment_keys:
            continue
        try:
            title = json_loader(metadata_key).get("title")
        except (OSError, ValueError):
            continue
        if not title:
            continue
        binaries = [
            key for key in attachment_keys
            if len(key.split("/")) == 6
            and key.split("/")[4] == "versions"
            and not key.endswith(".metadata.json")
        ]
        if not binaries:
            continue
        latest = max(binaries, key=lambda key: int(key.rsplit("/", 1)[1].split(".")[0]))
        index[title.casefold()] = latest
    return index


def load_inventory(archive_keys, json_loader=load_json):
    # Only list keys and fetch page metadata, never download page bodies here.
    records = defaultdict(lambda: {"versions": [], "attachments": set()})
    for key in archive_keys:
        parts = key.split("/")
        if len(parts) < 3 or not parts[1]:
            continue
        page_id = parts[1]
        if len(parts) == 4 and parts[2] == "versions":
            match = re.fullmatch(r"(\d+)\.json", parts[3])
            if match:
                records[page_id]["versions"].append(int(match.group(1)))
        elif len(parts) >= 5 and parts[2] == "attachments" and parts[3]:
            records[page_id]["attachments"].add(parts[3])
        elif len(parts) == 3 and parts[2] == "metadata.json":
            records[page_id]["metadata_key"] = key

    pages = []
    for page_id, data in records.items():
        if not data["versions"]:
            continue
        title = f"Page {page_id}"
        metadata = {}
        metadata_key = data.get("metadata_key")
        if metadata_key:
            try:
                metadata = json_loader(metadata_key)
            except (OSError, ValueError):
                pass
        title = metadata.get("title") or title
        pages.append({
            "id": page_id,
            "title": title,
            "versions": sorted(set(data["versions"])),
            "attachment_count": len(data["attachments"]),
        })

    return sorted(pages, key=lambda p: (p["title"].casefold(), p["id"]))


def flatten_page_tree(pages, hierarchy, expanded_page_ids=None):
    """Return visible archived pages with their tree depth and child indicator."""
    pages_by_id = {page["id"]: page for page in pages}
    flattened = []
    visited_pages = set()
    visited_nodes = set()
    hierarchy_page_ids = set()

    def collect_hierarchy_pages(node, ancestors=None):
        if not isinstance(node, dict):
            return
        page_id = str(node.get("root", ""))
        ancestors = ancestors or set()
        if page_id in ancestors:
            return
        if page_id in pages_by_id:
            hierarchy_page_ids.add(page_id)
        next_ancestors = ancestors | {page_id}
        children = node.get("children", [])
        if isinstance(children, list):
            for child in children:
                collect_hierarchy_pages(child, next_ancestors)

    def subtree_has_page(node, ancestors=None):
        if not isinstance(node, dict):
            return False
        page_id = str(node.get("root", ""))
        ancestors = ancestors or set()
        if page_id in ancestors:
            return False
        if page_id in pages_by_id:
            return True
        next_ancestors = ancestors | {page_id}
        children = node.get("children", [])
        return isinstance(children, list) and any(
            subtree_has_page(child, next_ancestors) for child in children
        )

    def visit(node, depth):
        if not isinstance(node, dict):
            return
        page_id = str(node.get("root", ""))
        if page_id and page_id in visited_nodes:
            return
        if page_id:
            visited_nodes.add(page_id)

        page = pages_by_id.get(page_id)
        child_depth = depth
        children = node.get("children", [])
        children = children if isinstance(children, list) else []
        has_children = any(subtree_has_page(child) for child in children)
        if page is not None and page_id not in visited_pages:
            visited_pages.add(page_id)
            flattened.append((page, depth, has_children))
            child_depth += 1

        if (
            page is None
            or expanded_page_ids is None
            or page_id in expanded_page_ids
        ):
            for child in children:
                visit(child, child_depth)

    if isinstance(hierarchy, list):
        for root in hierarchy:
            collect_hierarchy_pages(root)
            visit(root, 0)

    for page in pages:
        if page["id"] not in hierarchy_page_ids:
            flattened.append((page, 0, False))

    return flattened


def load_comments(page_id, archive_keys, json_loader=load_json):
    """Return the archived comment metadata objects for one page."""
    comments = []
    prefix = f"pages/{page_id}/comments/"
    for key in archive_keys:
        parts = key.split("/")
        if (
            key.startswith(prefix)
            and len(parts) == 5
            and parts[4] == "metadata.json"
        ):
            try:
                comments.append(json_loader(key))
            except (OSError, ValueError):
                continue
    return comments


def comment_view(comment):
    """Reduce a stored Confluence comment object to what the viewer needs."""
    extensions = comment.get("extensions") or {}
    inline = extensions.get("inlineProperties") or {}
    resolution = extensions.get("resolution") or {}
    history = comment.get("history") or {}
    author = (history.get("createdBy") or {}).get("displayName")
    body = ((comment.get("body") or {}).get("storage") or {}).get("value", "")
    return {
        "id": comment.get("id"),
        "author": author or "Unknown",
        "created": history.get("createdDate", ""),
        "location": extensions.get("location") or "footer",
        "resolved": (resolution.get("status") or "") == "resolved",
        "body": body,
        "marker_ref": inline.get("markerRef"),
        "selection": inline.get("originalSelection"),
    }


def visible_comments(page_id, archive_keys, json_loader=load_json):
    """Return the comments the viewer may display for a page.

    Footer comments are always shown. Inline comments appear only while they
    are unresolved, so settled discussions do not clutter the article.
    """
    visible = []
    for comment in load_comments(page_id, archive_keys, json_loader):
        view = comment_view(comment)
        if view["location"] == "inline" and view["resolved"]:
            continue
        visible.append(view)
    return sorted(visible, key=lambda item: item.get("created") or "")


def render_archive_browser(
    storage_name,
    archive_keys,
    hierarchy,
    json_loader,
    attachment_url_loader,
):
    """Render a page tree and version viewer for one archive destination."""
    state_prefix = storage_name.lower().replace(" ", "-")
    selection_key = f"{state_prefix}-selected-page-id"
    expanded_key = f"{state_prefix}-expanded-page-ids"
    known_parents_key = f"{state_prefix}-known-tree-parent-ids"
    query_key = "page" if state_prefix == "s3" else f"{state_prefix}-page"

    with st.container(border=True):
        st.subheader(f"{storage_name} archive")
        st.text_input(
            "Search pages",
            key=f"{state_prefix}-search",
            placeholder="Type to filter pages...",
        )
        search_text = st.session_state.get(f"{state_prefix}-search", "")
        inventory_cache_key = f"{state_prefix}-inventory-pages"
        if inventory_cache_key not in st.session_state:
            try:
                pages = load_inventory(archive_keys, json_loader)
            except Exception as exc:
                st.error(f"Could not read the {storage_name} inventory: {exc}")
                return
            st.session_state[inventory_cache_key] = pages
        else:
            pages = st.session_state[inventory_cache_key]
        if search_text:
            needle = search_text.casefold()
            pages = [page for page in pages if needle in page["title"].casefold()]

        page_index = {}
        for page in pages:
            page_index.setdefault(page["title"].casefold(), page["id"])
        page_ids = {page["id"] for page in pages}

        def resolve_attachment_url(filename, owner_title, current_page_id):
            owner_id = page_index.get(
                (owner_title or "").casefold()
            ) or current_page_id
            if not owner_id:
                return None
            index_key = f"{state_prefix}-attachment-index-{owner_id}"
            if index_key not in st.session_state:
                st.session_state[index_key] = load_attachment_index(
                    owner_id,
                    archive_keys,
                    json_loader,
                )
            key = st.session_state[index_key].get(filename.casefold())
            return attachment_url_loader(key) if key else None

        def select_page(page_id):
            st.session_state[selection_key] = page_id
            st.session_state.pop(f"{state_prefix}-version-{page_id}", None)
            st.query_params[query_key] = page_id

        def toggle_page_tree(page_id):
            expanded_page_ids = set(st.session_state[expanded_key])
            if page_id in expanded_page_ids:
                expanded_page_ids.remove(page_id)
            else:
                expanded_page_ids.add(page_id)
            st.session_state[expanded_key] = sorted(expanded_page_ids)

        page_columns = st.columns([1, 2], gap="large")
        selected_page = None

        with page_columns[0]:
            with st.container(
                border=True,
                key=f"{state_prefix}-page-tree",
            ):
                st.subheader(f"Pages ({len(pages)})")
                if not pages:
                    st.info("No archived page versions found under pages/.")
                else:
                    page_lookup = {page["id"]: page for page in pages}
                    requested_page = st.query_params.get(query_key)
                    if isinstance(requested_page, list):
                        requested_page = requested_page[0] if requested_page else None

                    selected_page_id = st.session_state.get(selection_key)
                    if requested_page in page_lookup and requested_page != selected_page_id:
                        selected_page_id = requested_page

                    complete_page_tree = flatten_page_tree(pages, hierarchy)
                    parent_page_ids = {
                        page["id"]
                        for page, _, has_children in complete_page_tree
                        if has_children
                    }
                    if expanded_key not in st.session_state:
                        expanded_page_ids = parent_page_ids
                    else:
                        known_parent_ids = set(
                            st.session_state.get(known_parents_key, [])
                        )
                        expanded_page_ids = set(st.session_state[expanded_key])
                        expanded_page_ids.update(parent_page_ids - known_parent_ids)
                        expanded_page_ids.intersection_update(parent_page_ids)
                    st.session_state[expanded_key] = sorted(expanded_page_ids)
                    st.session_state[known_parents_key] = sorted(parent_page_ids)

                    page_tree = flatten_page_tree(
                        pages,
                        hierarchy,
                        expanded_page_ids=expanded_page_ids,
                    )
                    if selected_page_id not in page_lookup:
                        selected_page_id = page_tree[0][0]["id"]
                    if selected_page_id != st.session_state.get(selection_key):
                        st.session_state.pop(
                            f"{state_prefix}-version-{selected_page_id}",
                            None,
                        )
                    st.session_state[selection_key] = selected_page_id
                    if requested_page != selected_page_id:
                        st.query_params[query_key] = selected_page_id

                    with st.container(
                        height=700,
                        key=f"{state_prefix}-page-tree-list",
                    ):
                        for page, depth, has_children in page_tree:
                            row_columns = st.columns(
                                [0.3 * depth if depth else 0.01, 0.3, 8],
                                gap="small",
                            )
                            with row_columns[1]:
                                if has_children:
                                    expanded = page["id"] in expanded_page_ids
                                    st.button(
                                        "▼" if expanded else "▶",
                                        key=f"toggle-page-{state_prefix}-{page['id']}",
                                        help=(
                                            "Collapse child pages"
                                            if expanded
                                            else "Expand child pages"
                                        ),
                                        on_click=toggle_page_tree,
                                        args=(page["id"],),
                                        width="stretch",
                                    )
                                else:
                                    st.markdown("•")
                            with row_columns[2]:
                                st.button(
                                    page["title"],
                                    key=f"page-{state_prefix}-{page['id']}",
                                    type=(
                                        "primary"
                                        if page["id"] == selected_page_id
                                        else "secondary"
                                    ),
                                    width="stretch",
                                    on_click=select_page,
                                    args=(page["id"],),
                                )
                    selected_page = page_lookup[selected_page_id]

        with page_columns[1]:
            with st.container(border=True):
                if selected_page is None:
                    st.subheader("Page content")
                    st.info("Select a page from the tree to view its archived content.")
                    return

                title_column, raw_column, version_column = st.columns([3, 1, 1])
                with title_column:
                    st.subheader(selected_page["title"])
                with raw_column:
                    show_raw = st.checkbox(
                        "Raw",
                        key=f"{state_prefix}-raw-{selected_page['id']}",
                        help="Show the full archived JSON for this version.",
                    )
                with version_column:
                    version_key = f"{state_prefix}-version-{selected_page['id']}"
                    versions = sorted(selected_page["versions"], reverse=True)
                    if st.session_state.get(version_key) not in versions:
                        st.session_state.pop(version_key, None)
                    selected_version = st.selectbox(
                        "Version",
                        versions,
                        format_func=lambda number: f"Version {number}",
                        key=version_key,
                        label_visibility="collapsed",
                    )

                comments_key = f"{state_prefix}-comments-{selected_page['id']}"
                if comments_key not in st.session_state:
                    st.session_state[comments_key] = visible_comments(
                        selected_page["id"],
                        archive_keys,
                        json_loader,
                    )
                page_comments = st.session_state[comments_key]
                st.caption(
                    f"{len(selected_page['versions'])} versions · "
                    f"{selected_page['attachment_count']} attachments · "
                    f"{len(page_comments)} comments"
                )
                key = (
                    f"pages/{selected_page['id']}/versions/"
                    f"{selected_version}.json"
                )
                try:
                    data = cached_archive_json(json_loader, key)
                    if show_raw:
                        st.json(data)
                    else:
                        storage = (data.get("body") or {}).get("storage") or {}
                        content = storage.get("value", "")
                        if content:
                            st.iframe(
                                src=(
                                    "data:text/html,"
                                    + quote(
                                        build_document(
                                            content,
                                            page_index,
                                            page_ids,
                                            "",
                                            current_page_id=selected_page["id"],
                                            attachment_url=resolve_attachment_url,
                                            comments=page_comments,
                                        ),
                                        safe="",
                                    )
                                ),
                                height=700,
                            )
                        elif "value" not in storage:
                            st.error(
                                "This archived version has no body.storage field. "
                                "The archive entry may be incomplete."
                            )
                        else:
                            st.info(
                                "This page version is empty; there is no content to display."
                            )
                            populated = versions_with_content(
                                selected_page["id"],
                                tuple(sorted(selected_page["versions"])),
                                lambda archive_key: cached_archive_json(
                                    json_loader, archive_key
                                ),
                            )
                            if populated:
                                st.caption(
                                    "Content is available in other archived versions: "
                                    + ", ".join(f"v{number}" for number in populated)
                                )
                except Exception as exc:
                    st.error(f"Could not read {key}: {exc}")


st.title("Confluence Archive Viewer")


def load_backend_checks():
    checks = {}
    for name, check in (
        ("Confluence", check_confluence),
        ("S3", check_s3),
        ("Bucket Name", check_bucket),
        ("Local Archive", check_local_directory),
    ):
        try:
            checks[name] = check()
        except Exception as exc:
            checks[name] = {"ok": False, "detail": str(exc)}
    return checks


if "backend-checks" not in st.session_state:
    st.session_state["backend-checks"] = load_backend_checks()
checks = st.session_state["backend-checks"]
check_columns = st.columns(4)
for column, check_name in zip(
    check_columns,
    ("Confluence", "S3", "Bucket Name", "Local Archive"),
):
    result = checks[check_name]
    ready = isinstance(result, dict) and result.get("ok") is True
    detail = result.get("detail", "") if isinstance(result, dict) else ""
    icon = "✓" if ready else "×"
    status = "Ready" if ready else "Not Ready"
    card_class = "ready" if ready else "not-ready"
    column.markdown(
        f"""
        <div class="status-card {card_class}" title="{escape(str(detail), quote=True)}">
            <span class="status-icon" aria-hidden="true">{icon}</span>
            <span class="status-copy">
                <span class="status-name">{escape(check_name)}</span>
                <span class="status-value">{status}</span>
            </span>
        </div>
        """,
        unsafe_allow_html=True,
    )

local_ready = (
    isinstance(checks["Local Archive"], dict)
    and checks["Local Archive"].get("ok") is True
)
s3_healthy = all(
    isinstance(checks[name], dict) and checks[name].get("ok") is True
    for name in ("S3", "Bucket Name")
)


def preload_archive_data():
    if local_ready and "local-archive-keys" not in st.session_state:
        try:
            keys = list_local_archive_keys()
            hierarchy = load_local_archive_hierarchy()
            pages = load_inventory(keys, load_local_archive_json)
            st.session_state["local-archive-keys"] = keys
            st.session_state["local-archive-hierarchy"] = hierarchy
            st.session_state["local-inventory-pages"] = pages
        except (OSError, ValueError) as exc:
            st.session_state["local-archive-error"] = str(exc)
    if s3_healthy and "s3-archive-keys" not in st.session_state:
        try:
            keys = list_archive_keys()
            hierarchy = load_archive_hierarchy()
            pages = load_inventory(keys, load_archive_json)
            st.session_state["s3-archive-keys"] = keys
            st.session_state["s3-archive-hierarchy"] = hierarchy
            st.session_state["s3-inventory-pages"] = pages
        except (OSError, ValueError) as exc:
            st.session_state["s3-archive-error"] = str(exc)


def invalidate_archive_cache():
    for key in list(st.session_state):
        if (
            key
            in (
                "local-inventory-pages",
                "s3-inventory-pages",
                "archive-json-cache",
            )
            or key.startswith(("local-archive-", "s3-archive-"))
            or key.startswith(("local-comments-", "s3-comments-"))
            or key.startswith(
                ("local-attachment-index-", "s3-attachment-index-")
            )
            or key.startswith("space-page-tree-")
        ):
            st.session_state.pop(key, None)
    st.session_state.pop("backend-checks", None)


if (
    (local_ready and "local-archive-keys" not in st.session_state)
    or (s3_healthy and "s3-archive-keys" not in st.session_state)
):
    with st.spinner("Loading archive data..."):
        preload_archive_data()
else:
    preload_archive_data()

st.markdown(
    """
    <style>
    .status-card {
        display: flex;
        align-items: center;
        gap: 0.8rem;
        min-height: 4.5rem;
        padding: 0.85rem 1rem;
        border: 1px solid;
        border-radius: 0.65rem;
        margin: 0 0 1rem;
    }
    .status-card.ready {
        color: #166534;
        background: #f0fdf4;
        border-color: #86efac;
    }
    .status-card.not-ready {
        color: #991b1b;
        background: #fef2f2;
        border-color: #fca5a5;
    }
    .status-icon {
        font-size: 1.6rem;
        font-weight: 700;
        line-height: 1;
    }
    .status-copy {
        display: flex;
        flex-direction: column;
        gap: 0.15rem;
    }
    .status-name {
        font-size: 0.9rem;
        font-weight: 600;
    }
    .status-value {
        font-size: 0.85rem;
    }
    :is(.st-key-page-tree, .st-key-s3-page-tree, .st-key-local-page-tree) button {
        min-height: 2rem;
        padding: 0.15rem 0.25rem;
        border: 0;
        background: transparent;
        box-shadow: none;
        color: inherit;
        justify-content: flex-start !important;
        text-align: left !important;
    }
    :is(.st-key-page-tree, .st-key-s3-page-tree, .st-key-local-page-tree) button > div {
        width: 100%;
        justify-content: flex-start !important;
        text-align: left;
    }
    :is(.st-key-page-tree, .st-key-s3-page-tree, .st-key-local-page-tree) button > div > span {
        width: 100%;
        justify-content: flex-start !important;
        text-align: left !important;
    }
    :is(.st-key-page-tree, .st-key-s3-page-tree, .st-key-local-page-tree) button [data-testid="stMarkdownContainer"] {
        width: 100%;
        text-align: left !important;
    }
    :is(.st-key-page-tree, .st-key-s3-page-tree, .st-key-local-page-tree) button [data-testid="stMarkdownContainer"] p {
        width: 100%;
        text-align: left !important;
    }
    :is(.st-key-page-tree, .st-key-s3-page-tree, .st-key-local-page-tree) button:hover {
        background: rgba(128, 128, 128, 0.12);
    }
    :is(.st-key-page-tree, .st-key-s3-page-tree, .st-key-local-page-tree) button:focus-visible {
        outline: 2px solid var(--primary-color);
        outline-offset: 1px;
    }
    :is(.st-key-page-tree, .st-key-s3-page-tree, .st-key-local-page-tree) [class*="st-key-toggle-page-"] button {
        justify-content: center !important;
        font-size: 1.35rem;
        line-height: 1;
    }
    :is(.st-key-page-tree, .st-key-s3-page-tree, .st-key-local-page-tree) button[kind="primary"] {
        color: var(--primary-color);
        font-weight: 700;
    }
    :is(.st-key-page-tree, .st-key-s3-page-tree, .st-key-local-page-tree) [data-testid="stMarkdown"] {
        text-align: left !important;
        color: var(--text-color);
    }
    :is(.st-key-page-tree, .st-key-s3-page-tree, .st-key-local-page-tree) [data-testid="stMarkdown"] p {
        display: flex;
        align-items: center;
        min-height: 2rem;
        margin: 0;
        padding: 0 0.25rem;
        line-height: 1;
    }
    :is(.st-key-page-tree-list, .st-key-s3-page-tree-list, .st-key-local-page-tree-list) {
        max-width: 100%;
        overflow-x: auto;
        overflow-y: hidden;
    }
    :is(.st-key-page-tree-list, .st-key-s3-page-tree-list, .st-key-local-page-tree-list) [data-testid="stHorizontalBlock"] {
        width: max-content;
        min-width: 100%;
        flex-wrap: nowrap !important;
    }
    :is(.st-key-page-tree-list, .st-key-s3-page-tree-list, .st-key-local-page-tree-list)
    [class*="st-key-page-"]:not([class*="toggle-page-"]) button {
        width: max-content !important;
        min-width: 100%;
        white-space: nowrap;
    }
    :is(.st-key-page-tree-list, .st-key-s3-page-tree-list, .st-key-local-page-tree-list)
    [class*="st-key-page-"]:not([class*="toggle-page-"]) button
    [data-testid="stMarkdownContainer"],
    :is(.st-key-page-tree-list, .st-key-s3-page-tree-list, .st-key-local-page-tree-list)
    [class*="st-key-page-"]:not([class*="toggle-page-"]) button
    [data-testid="stMarkdownContainer"] p {
        width: max-content;
        min-width: 100%;
        max-width: none;
        overflow: visible;
        text-overflow: clip;
        white-space: nowrap;
    }
    .st-key-export-panel-body,
    .st-key-space-export-panel-body {
        animation: export-panel-reveal 0.25s ease-in-out;
    }
    @keyframes export-panel-reveal {
        from {
            opacity: 0;
            transform: translateY(-0.4rem);
        }
        to {
            opacity: 1;
            transform: translateY(0);
        }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# Single destination control for both export and archive browsing.
# Default is Local so exports run in the local context by default.
destination = st.segmented_control(
    "Export / archive destination",
    options=("Local", "S3"),
    default="Local",
    key="archive-destination",
    label_visibility="collapsed",
    width="stretch",
)

if "export_panel_visible" not in st.session_state:
    st.session_state["export_panel_visible"] = True


def toggle_export_panel():
    st.session_state["export_panel_visible"] = (
        not st.session_state["export_panel_visible"]
    )


with st.container(border=True):
    _hdr_cols = st.columns([5, 1])
    with _hdr_cols[0]:
        st.subheader("Export Confluence page")
    with _hdr_cols[1]:
        _visible = st.session_state["export_panel_visible"]
        st.button(
            "▲" if _visible else "▼",
            key="toggle-export-panel",
            width="stretch",
            help="Hide/show export panel fields",
            on_click=toggle_export_panel,
        )

    if st.session_state["export_panel_visible"]:
        with st.container(key="export-panel-body"):
            st.caption(
                "Timestamp boundaries are inclusive and interpreted as UTC. "
                "Leave them unchecked to export the full available history."
            )
            start_enabled, end_enabled = st.columns(2)
            with start_enabled:
                include_start_timestamp = st.checkbox(
                    "Filter by start timestamp",
                    key="export-start-enabled",
                )
            with end_enabled:
                include_end_timestamp = st.checkbox(
                    "Filter by end timestamp",
                    key="export-end-enabled",
                )

            with st.form("page-export-form"):
                destination_value = (
                    S3_BUCKET if destination == "S3" else LOCAL_DIRECTORY_PATH
                )
                st.text_input(
                    "S3 bucket" if destination == "S3" else "Local directory",
                    value=destination_value,
                    disabled=True,
                )
                page_id = st.text_input("Confluence page ID", key="export-page-id")
                recursive = st.selectbox(
                    "Recursive",
                    options=(False, True),
                    format_func=lambda value: "True" if value else "False",
                    index=0,
                    key="export-recursive",
                )
                timestamp_columns = st.columns(2)
                with timestamp_columns[0]:
                    start_timestamp = st.datetime_input(
                        "Start timestamp (UTC)",
                        value=None,
                        disabled=not include_start_timestamp,
                        key="export-start-timestamp",
                    )
                with timestamp_columns[1]:
                    end_timestamp = st.datetime_input(
                        "End timestamp (UTC)",
                        value=None,
                        disabled=not include_end_timestamp,
                        key="export-end-timestamp",
                    )
                prepare_export = st.form_submit_button(
                    "Load pages",
                    type="primary",
                    disabled=not (
                        isinstance(checks["Confluence"], dict)
                        and checks["Confluence"].get("ok") is True
                    ),
                )

            if prepare_export:
                if not page_id.strip():
                    st.session_state["export_prepare_error"] = (
                        "Confluence page ID is required."
                    )
                    st.session_state.pop("export_plan", None)
                elif (
                    include_start_timestamp
                    and include_end_timestamp
                    and start_timestamp is not None
                    and end_timestamp is not None
                    and start_timestamp > end_timestamp
                ):
                    st.session_state["export_prepare_error"] = (
                        "Start timestamp must be less than or equal to end timestamp."
                    )
                    st.session_state.pop("export_plan", None)
                else:
                    try:
                        with st.spinner("Loading page information from Confluence..."):
                            root_page_id = page_id.strip()
                            if recursive:
                                page_tree = load_page_tree(root_page_id)
                            else:
                                page_tree = {
                                    "page_id": root_page_id,
                                    "title": load_page_title(root_page_id),
                                    "children": [],
                                }
                    except Exception as exc:
                        st.session_state["export_prepare_error"] = str(exc)
                        st.session_state.pop("export_plan", None)
                    else:
                        previous_plan = st.session_state.get("export_plan")
                        if previous_plan:
                            for old_node, _ in flatten_export_tree(previous_plan["tree"]):
                                st.session_state.pop(
                                    f"export-page-selected-{old_node['page_id']}",
                                    None,
                                )
                        for node, _ in flatten_export_tree(page_tree):
                            st.session_state[
                                f"export-page-selected-{node['page_id']}"
                            ] = True
                        st.session_state["export_plan"] = {
                            "tree": page_tree,
                            "recursive": recursive,
                            "destination": "local" if destination == "Local" else "s3",
                            "start_timestamp": (
                                start_timestamp if include_start_timestamp else None
                            ),
                            "end_timestamp": (
                                end_timestamp if include_end_timestamp else None
                            ),
                        }
                        st.session_state.pop("export_prepare_error", None)
                        st.session_state.pop("last_export_result", None)

            if error := st.session_state.get("export_prepare_error"):
                st.error(f"Could not load pages: {error}")

            if plan := st.session_state.get("export_plan"):
                tree_rows = flatten_export_tree(plan["tree"])
                if plan["recursive"]:
                    st.caption(
                        f"{len(tree_rows)} pages found below "
                        f"{plan['tree']['title']!r}. Select the pages to export."
                    )
                    with st.container(height=480):
                        for node, depth in tree_rows:
                            indent, checkbox_column = st.columns(
                                [0.04 * depth if depth else 0.01, 1],
                                gap="small",
                            )
                            with checkbox_column:
                                st.checkbox(
                                    node["title"],
                                    key=f"export-page-selected-{node['page_id']}",
                                    help=f"Confluence page ID: {node['page_id']}",
                                )
                else:
                    st.info(
                        "Recursive export is off. Only the requested page will be "
                        "exported."
                    )
                    node = plan["tree"]
                    st.checkbox(
                        node["title"],
                        value=True,
                        disabled=True,
                        key=f"export-page-selected-{node['page_id']}",
                        help=f"Confluence page ID: {node['page_id']}",
                    )

                selected_pages = [
                    node
                    for node, _ in tree_rows
                    if st.session_state.get(
                        f"export-page-selected-{node['page_id']}",
                        not plan["recursive"],
                    )
                ]
                destination_ready = (
                    local_ready if destination == "Local" else s3_healthy
                )

                if not selected_pages:
                    st.warning("Select at least one page to start the export.")
                elif not destination_ready:
                    if destination == "Local":
                        detail = checks["Local Archive"].get("detail", "")
                    else:
                        detail = (
                            checks.get("S3", {}).get("detail", "")
                            or checks.get("Bucket Name", {}).get("detail", "")
                        )
                    st.warning(f"The selected destination is not ready: {detail}")
                elif st.button(
                    f"Export {len(selected_pages)} selected page(s) to "
                    f"{'S3' if plan['destination'] == 's3' else 'local storage'}",
                    type="primary",
                    key="start-page-export",
                ):
                    st.session_state.pop("last_export_result", None)
                    archived = 0
                    failed = 0
                    page_results = []
                    total_duration = 0.0
                    total_versions = 0
                    total_attachments = 0
                    total_comments = 0
                    progress = st.progress(0, text="Starting page exports...")
                    with st.status("Export in progress", expanded=True) as export_status:
                        for index, node in enumerate(selected_pages, start=1):
                            export_status.write(
                                f"Exporting {node['title']} ({node['page_id']}) "
                                f"— page {index} of {len(selected_pages)}"
                            )
                            try:
                                response = export_page(
                                    node["page_id"],
                                    recursive=False,
                                    start_timestamp=plan["start_timestamp"],
                                    end_timestamp=plan["end_timestamp"],
                                    destination=plan["destination"],
                                )
                                page_archived = response["pages_archived"]
                                page_failed = response["pages_failed"]
                                if page_archived + page_failed != 1:
                                    raise ValueError(
                                        "Exporter API returned an unexpected page count."
                                    )
                                archived += page_archived
                                failed += page_failed
                                api_results = response.get("results") or []
                                detail = (
                                    api_results[0].get("detail", "")
                                    if api_results and isinstance(api_results[0], dict)
                                    else ""
                                )
                                api_result = (
                                    api_results[0]
                                    if api_results and isinstance(api_results[0], dict)
                                    else {}
                                )
                                page_duration = response.get("duration_seconds", "")
                                if isinstance(page_duration, (int, float)):
                                    total_duration += page_duration
                                page_versions = api_result.get("versions_exported", "")
                                if isinstance(page_versions, int):
                                    total_versions += page_versions
                                page_attachments = api_result.get(
                                    "attachments_exported", ""
                                )
                                if isinstance(page_attachments, int):
                                    total_attachments += page_attachments
                                page_comments = api_result.get("comments_exported", "")
                                if isinstance(page_comments, int):
                                    total_comments += page_comments
                                page_results.append({
                                    "Page": node["title"],
                                    "Page ID": node["page_id"],
                                    "Status": "Exported" if page_archived else "Failed",
                                    "Working time": page_duration,
                                    "Versions": page_versions,
                                    "Attachments": page_attachments,
                                    "Comments": page_comments,
                                    "Details": detail,
                                })
                            except Exception as exc:
                                failed += 1
                                page_results.append({
                                    "Page": node["title"],
                                    "Page ID": node["page_id"],
                                    "Status": "Failed",
                                    "Working time": "",
                                    "Versions": "",
                                    "Attachments": "",
                                    "Comments": "",
                                    "Details": str(exc),
                                })
                            progress.progress(
                                index / len(selected_pages),
                                text=(
                                    f"Completed {index} of {len(selected_pages)} "
                                    "page exports"
                                ),
                            )
                        export_status.update(
                            label="Export completed",
                            state="complete",
                            expanded=False,
                        )
                    st.session_state["last_export_result"] = {
                        "pages_archived": archived,
                        "pages_failed": failed,
                        "results": page_results,
                        "destination": plan["destination"],
                        "total_duration": round(total_duration, 3),
                        "total_versions": total_versions,
                        "total_attachments": total_attachments,
                        "total_comments": total_comments,
                    }
                    invalidate_archive_cache()
                    st.rerun()

            if result := st.session_state.get("last_export_result"):
                destination_label = (
                    "S3" if result.get("destination", "s3") == "s3" else "local storage"
                )
                st.success(
                    f"{result['pages_archived']} pages exported successfully to "
                    f"{destination_label}."
                )
                if result["pages_failed"]:
                    st.warning(f"{result['pages_failed']} pages failed to export.")
                metric_columns = st.columns(5)
                metric_columns[0].metric(
                    "Total time",
                    f"{result.get('total_duration', 0)} s",
                )
                metric_columns[1].metric(
                    "Pages",
                    result["pages_archived"],
                )
                metric_columns[2].metric(
                    "Versions",
                    result.get("total_versions", 0),
                )
                metric_columns[3].metric(
                    "Attachments",
                    result.get("total_attachments", 0),
                )
                metric_columns[4].metric(
                    "Comments",
                    result.get("total_comments", 0),
                )
                st.dataframe(result["results"], hide_index=True, width="stretch")

if "space_export_panel_visible" not in st.session_state:
    st.session_state["space_export_panel_visible"] = True


def toggle_space_export_panel():
    st.session_state["space_export_panel_visible"] = (
        not st.session_state["space_export_panel_visible"]
    )


with st.container(border=True):
    _space_hdr_cols = st.columns([5, 1])
    with _space_hdr_cols[0]:
        st.subheader("Export Confluence space")
    with _space_hdr_cols[1]:
        _space_visible = st.session_state["space_export_panel_visible"]
        st.button(
            "▲" if _space_visible else "▼",
            key="toggle-space-export-panel",
            width="stretch",
            help="Hide/show space export panel fields",
            on_click=toggle_space_export_panel,
        )

    if st.session_state["space_export_panel_visible"]:
        with st.container(key="space-export-panel-body"):
            st.caption(
                "Spaces are exported recursively from their homepage. "
                "Load every accessible space or a single space by name."
            )
            st.text_input(
                "S3 bucket" if destination == "S3" else "Local directory",
                value=(
                    S3_BUCKET if destination == "S3" else LOCAL_DIRECTORY_PATH
                ),
                disabled=True,
            )
            all_spaces = st.checkbox("All spaces", key="space-export-all")
            space_name = st.text_input(
                "Space name",
                key="space-export-name",
                disabled=all_spaces,
            )
            load_spaces = st.button(
                "Load spaces",
                type="primary",
                key="load-space-export",
                disabled=not (
                    isinstance(checks["Confluence"], dict)
                    and checks["Confluence"].get("ok") is True
                ),
            )

            if load_spaces:
                st.session_state.pop("space-export-error", None)
                st.session_state.pop("last_space_export_result", None)
                try:
                    with st.spinner(
                        "Loading spaces and counting pages from Confluence..."
                    ):
                        if all_spaces:
                            loaded_spaces = []
                            for space in list_spaces():
                                details = load_space_details(
                                    space.get("space_name") or space["space_key"]
                                )
                                root_page_id = (
                                    details.get("root_page_id")
                                    or space.get("page_id")
                                )
                                loaded_spaces.append({
                                    "space_key": str(
                                        details.get("space_key")
                                        or space.get("space_key", "")
                                    ),
                                    "space_name": str(
                                        details.get("space_name")
                                        or space.get("space_name", "")
                                    ),
                                    "root_page_id": root_page_id,
                                    "total_pages": space_page_count(
                                        root_page_id,
                                        int(details.get("total_pages") or 0),
                                    ),
                                })
                        else:
                            requested_space = space_name.strip()
                            if not requested_space:
                                raise ValueError("Space name is required.")
                            details = load_space_details(requested_space)
                            root_page_id = details.get("root_page_id")
                            loaded_spaces = [{
                                "space_key": str(details.get("space_key", "")),
                                "space_name": str(
                                    details.get("space_name") or requested_space
                                ),
                                "root_page_id": root_page_id,
                                "total_pages": space_page_count(
                                    root_page_id,
                                    int(details.get("total_pages") or 0),
                                ),
                            }]
                except Exception as exc:
                    st.session_state["space-export-error"] = str(exc)
                    st.session_state.pop("space-export-plan", None)
                else:
                    st.session_state["space-export-plan"] = loaded_spaces
                    for space in loaded_spaces:
                        st.session_state[
                            f"space-export-selected-{space['space_key']}"
                        ] = True

            if error := st.session_state.get("space-export-error"):
                st.error(f"Could not load spaces: {error}")

            if space_plan := st.session_state.get("space-export-plan"):
                st.caption(
                    f"{len(space_plan)} space(s) loaded. "
                    "Select the spaces to export."
                )
                with st.container(height=320):
                    for space in space_plan:
                        st.checkbox(
                            f"{space['space_name']} ({space['space_key']}) — "
                            f"{space['total_pages']} pages",
                            key=f"space-export-selected-{space['space_key']}",
                            help=f"Homepage page ID: {space.get('root_page_id')}",
                        )

                selected_spaces = [
                    space
                    for space in space_plan
                    if st.session_state.get(
                        f"space-export-selected-{space['space_key']}"
                    )
                ]
                space_destination_ready = (
                    local_ready if destination == "Local" else s3_healthy
                )

                if not selected_spaces:
                    st.warning("Select at least one space to start the export.")
                elif not space_destination_ready:
                    if destination == "Local":
                        detail = checks["Local Archive"].get("detail", "")
                    else:
                        detail = (
                            checks.get("S3", {}).get("detail", "")
                            or checks.get("Bucket Name", {}).get("detail", "")
                        )
                    st.warning(f"The selected destination is not ready: {detail}")
                elif st.button(
                    f"Export {len(selected_spaces)} selected space(s) to "
                    f"{'S3' if destination == 'S3' else 'local storage'}",
                    type="primary",
                    key="start-space-export",
                ):
                    st.session_state.pop("last_space_export_result", None)
                    space_results = []
                    spaces_archived = 0
                    spaces_partial = 0
                    spaces_failed = 0
                    pages_archived = 0
                    pages_failed = 0
                    total_versions = 0
                    total_attachments = 0
                    total_comments = 0
                    total_duration = 0.0
                    export_destination = (
                        "local" if destination == "Local" else "s3"
                    )
                    for space in selected_spaces:
                        space_name_label = space["space_name"]
                        space_progress = st.progress(
                            0,
                            text=(
                                f"{space_name_label}: preparing "
                                f"{space['total_pages']} pages..."
                            ),
                        )
                        try:
                            if not space.get("root_page_id"):
                                raise ValueError(
                                    "Space homepage page ID is unavailable."
                                )
                            space_pages = [
                                node
                                for node, _ in flatten_export_tree(
                                    cached_space_tree(space["root_page_id"])
                                )
                            ]
                        except Exception as exc:
                            spaces_failed += 1
                            space_results.append({
                                "Space": space_name_label,
                                "Key": space["space_key"],
                                "Status": "Failed",
                                "Pages": "",
                                "Failed pages": "",
                                "Versions": "",
                                "Attachments": "",
                                "Comments": "",
                                "Working time": "",
                                "Details": str(exc),
                            })
                            space_progress.progress(
                                1.0,
                                text=f"{space_name_label}: failed — {exc}",
                            )
                            continue

                        space_pages_archived = 0
                        space_pages_failed = 0
                        space_duration = 0.0
                        space_versions = 0
                        space_attachments = 0
                        space_comments = 0
                        failure_details = []
                        total_space_pages = len(space_pages)
                        if not total_space_pages:
                            space_progress.progress(
                                1.0,
                                text=f"{space_name_label}: no pages found.",
                            )
                        for index, node in enumerate(space_pages, start=1):
                            space_progress.progress(
                                (index - 1) / total_space_pages,
                                text=(
                                    f"{space_name_label}: exporting page "
                                    f"{index}/{total_space_pages} — {node['title']}"
                                ),
                            )
                            try:
                                response = export_page(
                                    node["page_id"],
                                    recursive=False,
                                    start_timestamp=None,
                                    end_timestamp=None,
                                    destination=export_destination,
                                )
                                page_archived = response["pages_archived"]
                                page_failed = response["pages_failed"]
                                if page_archived + page_failed != 1:
                                    raise ValueError(
                                        "Exporter API returned an unexpected "
                                        "page count."
                                    )
                                space_pages_archived += page_archived
                                space_pages_failed += page_failed
                                api_results = response.get("results") or []
                                api_result = (
                                    api_results[0]
                                    if api_results
                                    and isinstance(api_results[0], dict)
                                    else {}
                                )
                                detail = api_result.get("detail", "")
                                if detail:
                                    failure_details.append(
                                        f"{node['title']}: {detail}"
                                    )
                                page_duration = response.get(
                                    "duration_seconds", ""
                                )
                                if isinstance(page_duration, (int, float)):
                                    space_duration += page_duration
                                page_versions = api_result.get(
                                    "versions_exported", ""
                                )
                                if isinstance(page_versions, int):
                                    space_versions += page_versions
                                page_attachments = api_result.get(
                                    "attachments_exported", ""
                                )
                                if isinstance(page_attachments, int):
                                    space_attachments += page_attachments
                                page_comments = api_result.get(
                                    "comments_exported", ""
                                )
                                if isinstance(page_comments, int):
                                    space_comments += page_comments
                            except Exception as exc:
                                space_pages_failed += 1
                                failure_details.append(f"{node['title']}: {exc}")
                            space_progress.progress(
                                index / total_space_pages,
                                text=(
                                    f"{space_name_label}: page "
                                    f"{index}/{total_space_pages} done — "
                                    f"{space_pages_archived} archived, "
                                    f"{space_pages_failed} failed"
                                ),
                            )

                        if space_pages_failed == 0:
                            space_status = "Exported"
                        elif space_pages_archived:
                            space_status = "Partial"
                        else:
                            space_status = "Failed"
                        if space_status == "Failed":
                            spaces_failed += 1
                        else:
                            spaces_archived += 1
                            if space_status == "Partial":
                                spaces_partial += 1
                        pages_archived += space_pages_archived
                        pages_failed += space_pages_failed
                        total_duration += space_duration
                        total_versions += space_versions
                        total_attachments += space_attachments
                        total_comments += space_comments
                        details_text = "; ".join(failure_details[:3])
                        if len(failure_details) > 3:
                            details_text += (
                                f" (+{len(failure_details) - 3} more)"
                            )
                        space_results.append({
                            "Space": space_name_label,
                            "Key": space["space_key"],
                            "Status": space_status,
                            "Pages": space_pages_archived,
                            "Failed pages": space_pages_failed,
                            "Versions": space_versions,
                            "Attachments": space_attachments,
                            "Comments": space_comments,
                            "Working time": round(space_duration, 3),
                            "Details": details_text,
                        })
                    st.session_state["last_space_export_result"] = {
                        "spaces_archived": spaces_archived,
                        "spaces_partial": spaces_partial,
                        "spaces_failed": spaces_failed,
                        "pages_archived": pages_archived,
                        "pages_failed": pages_failed,
                        "results": space_results,
                        "destination": (
                            "local" if destination == "Local" else "s3"
                        ),
                        "total_duration": round(total_duration, 3),
                        "total_versions": total_versions,
                        "total_attachments": total_attachments,
                        "total_comments": total_comments,
                    }
                    invalidate_archive_cache()
                    st.rerun()

            if result := st.session_state.get("last_space_export_result"):
                destination_label = (
                    "S3"
                    if result.get("destination", "s3") == "s3"
                    else "local storage"
                )
                st.success(
                    f"{result['spaces_archived']} spaces exported successfully to "
                    f"{destination_label}."
                )
                if result["spaces_failed"]:
                    st.warning(
                        f"{result['spaces_failed']} spaces failed to export."
                    )
                if result.get("spaces_partial"):
                    st.warning(
                        f"{result['spaces_partial']} spaces exported partially; "
                        "see the details column."
                    )
                space_metric_columns = st.columns(6)
                space_metric_columns[0].metric(
                    "Total time",
                    f"{result.get('total_duration', 0)} s",
                )
                space_metric_columns[1].metric(
                    "Spaces",
                    result["spaces_archived"],
                )
                space_metric_columns[2].metric(
                    "Pages",
                    result["pages_archived"],
                )
                space_metric_columns[3].metric(
                    "Versions",
                    result.get("total_versions", 0),
                )
                space_metric_columns[4].metric(
                    "Attachments",
                    result.get("total_attachments", 0),
                )
                space_metric_columns[5].metric(
                    "Comments",
                    result.get("total_comments", 0),
                )
                st.dataframe(
                    result["results"],
                    hide_index=True,
                    width="stretch",
                )

st.subheader("Archive browser")

if destination == "S3":
    if s3_healthy:
        s3_error = st.session_state.get("s3-archive-error")
        archive_keys = st.session_state.get("s3-archive-keys")
        hierarchy = st.session_state.get("s3-archive-hierarchy")
        if s3_error:
            st.error(f"Could not read the S3 archive: {s3_error}")
        elif archive_keys is None or hierarchy is None:
            st.info("The S3 archive inventory has not been loaded yet.")
        else:
            render_archive_browser(
                "S3",
                archive_keys,
                hierarchy,
                load_archive_json,
                presigned_attachment_url,
            )
    else:
        st.info("The S3 archive browser is unavailable until S3 and the bucket are ready.")
else:
    if local_ready:
        local_error = st.session_state.get("local-archive-error")
        archive_keys = st.session_state.get("local-archive-keys")
        hierarchy = st.session_state.get("local-archive-hierarchy")
        if local_error:
            st.error(f"Could not read the local archive: {local_error}")
        elif archive_keys is None or hierarchy is None:
            st.info("The local archive inventory has not been loaded yet.")
        else:
            render_archive_browser(
                "Local",
                archive_keys,
                hierarchy,
                load_local_archive_json,
                local_attachment_url,
            )
    else:
        local_detail = checks["Local Archive"].get("detail", "")
        st.info(f"Local archive browser is unavailable: {local_detail}")
