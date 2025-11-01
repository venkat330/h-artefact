# ...existing code...
import warnings
import requests
import os
import argparse
import time
from typing import List, Optional, Dict, Any
import shutil
import subprocess
try:
    import html2text
except Exception:
    html2text = None

# Suppress urllib3 NotOpenSSLWarning when Python is linked against LibreSSL
try:
    from urllib3.exceptions import NotOpenSSLWarning
    warnings.filterwarnings("ignore", category=NotOpenSSLWarning)
except Exception:
    pass

# === CONFIG ===
# Base URL for Confluence Cloud (keep the '/wiki' suffix if your instance uses it)
BASE_URL = os.environ.get("CONFLUENCE_BASE_URL", "https://venkat330.atlassian.net/wiki")
# Prefer environment variables for credentials; fallback to hardcoded values if present
EMAIL = os.environ.get("CONFLUENCE_EMAIL", "venkat.330@gmail.com")
API_TOKEN = os.environ.get("CONFLUENCE_API_TOKEN", "")
SPACE_KEY = os.environ.get("CONFLUENCE_SPACE_KEY", "TEST")
EXPORT_DIR = os.environ.get("CONFLUENCE_EXPORT_DIR", "confluence_export")

# === SETUP ===
auth = (EMAIL, API_TOKEN)
os.makedirs(EXPORT_DIR, exist_ok=True)

DEFAULT_PAGE_LIMIT = 100

def safe_filename(name: str) -> str:
    return name.replace("/", "_").replace("\\", "_").strip()

def request_with_retry(url: str, params: Optional[Dict[str, Any]] = None, stream: bool = False, max_retries: int = 3):
    attempts = 0
    while True:
        try:
            resp = requests.get(url, params=params, auth=auth, stream=stream, timeout=30)
            resp.raise_for_status()
            return resp
        except requests.RequestException as e:
            attempts += 1
            if attempts >= max_retries:
                raise
            time.sleep(1 * attempts)


def paginate(url: str, params: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    p = params.copy() if params else {}
    p.update({"limit": DEFAULT_PAGE_LIMIT})
    start = 0
    while True:
        p.update({"start": start})
        resp = request_with_retry(url, params=p)
        data = resp.json()
        page_results = data.get("results") or data.get("page", {}).get("results") or []
        results.extend(page_results)
        size = len(page_results)
        if size < DEFAULT_PAGE_LIMIT:
            break
        start += size
    return results


# Get all pages in the space (paginated)
def get_space_pages():
    url = f"{BASE_URL}/rest/api/space/{SPACE_KEY}/content"
    params = {"type": "page"}
    return paginate(url, params=params)


def detect_program(name: str) -> Optional[str]:
    """Return path to program if available on PATH, else None."""
    return shutil.which(name)


def convert_html_to_md(title: str) -> bool:
    html_path = os.path.join(EXPORT_DIR, f"{safe_filename(title)}.html")
    md_path = os.path.join(EXPORT_DIR, f"{safe_filename(title)}.md")
    if not os.path.exists(html_path):
        print(f"⚠️ HTML not found, skipping MD conversion: {html_path}")
        return False

    # Prefer pure-Python html2text when available
    if html2text:
        try:
            h = html2text.HTML2Text()
            h.ignore_links = False
            with open(html_path, 'r', encoding='utf-8') as f:
                html = f.read()
            md = h.handle(html)
            with open(md_path, 'w', encoding='utf-8') as f:
                f.write(md)
            print(f"📝 Converted HTML to MD with html2text: {md_path}")
            return True
        except Exception as e:
            print(f"⚠️ html2text conversion failed: {e}")
            return False

    # Fallback: try pandoc if present on PATH
    pandoc = detect_program("pandoc")
    if pandoc:
        cmd = [pandoc, "-f", "html", "-t", "markdown", "-o", md_path, html_path]
        try:
            subprocess.run(cmd, check=True)
            print(f"📝 Converted HTML to MD: {md_path}")
            return True
        except subprocess.CalledProcessError as e:
            print(f"⚠️ pandoc failed: {e}")
            return False

    print("⚠️ No method available to convert HTML to MD (install html2text or pandoc)")
    return False
    return False


# Get a page by title within the space
def get_page_by_title(title: str):
    url = f"{BASE_URL}/rest/api/content"
    params = {"title": title, "spaceKey": SPACE_KEY, "expand": ""}
    results = paginate(url, params=params)
    return results[0] if results else None


# Save page as HTML
def get_page_content(page_id: str, title: str):
    url = f"{BASE_URL}/rest/api/content/{page_id}"
    params = {"expand": "body.view"}
    response = request_with_retry(url, params=params)
    html_content = response.json()["body"]["view"]["value"]

    filename = os.path.join(EXPORT_DIR, f"{safe_filename(title)}.html")
    with open(filename, "w", encoding="utf-8") as f:
        f.write(html_content)
    print(f"✅ Saved page: {filename}")


# Download attachments (paginated)
def download_attachments(page_id: str):
    url = f"{BASE_URL}/rest/api/content/{page_id}/child/attachment"
    attachments = paginate(url)
    for att in attachments:
        download_link = att.get("_links", {}).get("download")
        if not download_link:
            continue
        filename = safe_filename(att.get("title", "attachment"))
        file_url = f"{BASE_URL}{download_link}"

        resp = request_with_retry(file_url, stream=True)
        out_path = os.path.join(EXPORT_DIR, filename)
        with open(out_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)
        print(f"📎 Downloaded attachment: {out_path}")

# Get direct child pages (paginated)
def get_child_pages(page_id: str):
    url = f"{BASE_URL}/rest/api/content/{page_id}/child/page"
    return paginate(url)


# Download a page and its children (optionally recursive)
def download_page_and_children(page_id: str, title: str, recursive: bool = False, convert_md: bool = False):
    get_page_content(page_id, title)
    download_attachments(page_id)
    if convert_md:
        convert_html_to_md(title)

    children = get_child_pages(page_id)
    for child in children:
        child_id = child.get("id")
        child_title = child.get("title", f"child-{child_id}")
        if recursive:
            download_page_and_children(child_id, child_title, recursive, convert_md=convert_md)
        else:
            get_page_content(child_id, child_title)
            download_attachments(child_id)
            if convert_md:
                convert_html_to_md(child_title)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Export Confluence page(s) to local folder")
    group = parser.add_mutually_exclusive_group(required=False)
    group.add_argument("--page-id", help="Confluence page ID to download")
    group.add_argument("--page-title", help="Confluence page title to download (within configured SPACE_KEY)")
    parser.add_argument("--recursive", action="store_true", help="Also download child pages recursively")
    parser.add_argument("--to-md", action="store_true", help="Also convert exported HTML to Markdown using html2text")
    args = parser.parse_args()

    if args.page_id:
        # Fetch title for nicer filenames
        meta = request_with_retry(f"{BASE_URL}/rest/api/content/{args.page_id}")
        title = meta.json().get("title", args.page_id)
        download_page_and_children(args.page_id, title, recursive=args.recursive, convert_md=args.to_md)
    elif args.page_title:
        page = get_page_by_title(args.page_title)
        if not page:
            print(f"❌ Page titled '{args.page_title}' not found in space {SPACE_KEY}.")
        else:
            download_page_and_children(page.get("id"), page.get("title"), recursive=args.recursive, convert_md=args.to_md)
    else:
        # default behavior: download all pages in the space
        pages = get_space_pages()
        for page in pages:
            page_id = page.get("id")
            title = page.get("title", page_id)
            download_page_and_children(page_id, title, recursive=False, convert_md=args.to_md)

