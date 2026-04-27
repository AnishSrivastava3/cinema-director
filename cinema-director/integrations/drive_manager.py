#!/opt/homebrew/bin/python3
"""
Google Drive integration for uploading generated images.
Runs in mock mode when USE_MOCK_SHEETS=true or credentials are not available.
"""

import os
import uuid
from pathlib import Path


def upload_image(
    image_bytes: bytes,
    filename: str,
    mime_type: str = "image/png",
    verbose: bool = False,
) -> str:
    """
    Upload an image to Google Drive and return a shareable URL.

    Args:
        image_bytes: Raw image bytes.
        filename: Filename to use in Drive.
        mime_type: MIME type of the image.
        verbose: Print progress.

    Returns:
        Shareable Google Drive URL string.
        In mock mode, saves locally and returns a file:// URL.
    """
    use_mock = os.environ.get("USE_MOCK_SHEETS", "true").lower() == "true"
    creds_path = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "")

    if use_mock or not creds_path or not os.path.exists(creds_path):
        return _mock_upload(image_bytes, filename, verbose)

    return _real_upload(image_bytes, filename, mime_type, verbose)


def _mock_upload(image_bytes: bytes, filename: str, verbose: bool) -> str:
    """Save image locally and return a file:// URL."""
    mock_dir = Path("data/mock_images")
    mock_dir.mkdir(parents=True, exist_ok=True)
    path = mock_dir / filename
    path.write_bytes(image_bytes)
    url = f"file://{path.resolve()}"
    if verbose:
        print(f"    [Drive MOCK] Saved: {path} → {url}")
    return url


def _real_upload(
    image_bytes: bytes,
    filename: str,
    mime_type: str,
    verbose: bool,
) -> str:
    """Upload to Google Drive and return a shareable URL."""
    try:
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaInMemoryUpload
        from google.oauth2.service_account import Credentials
    except ImportError:
        raise RuntimeError(
            "google-api-python-client is required. "
            "Run: pip install google-api-python-client google-auth"
        )

    import io

    creds_path = os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]
    folder_id = os.environ.get("DRIVE_FOLDER_ID", "")

    scopes = ["https://www.googleapis.com/auth/drive.file"]
    creds = Credentials.from_service_account_file(creds_path, scopes=scopes)
    service = build("drive", "v3", credentials=creds)

    metadata: dict = {"name": filename}
    if folder_id:
        metadata["parents"] = [folder_id]

    media = MediaInMemoryUpload(image_bytes, mimetype=mime_type)
    file = service.files().create(
        body=metadata,
        media_body=media,
        fields="id",
    ).execute()

    file_id = file.get("id")

    # Make the file publicly readable so the =IMAGE() formula can render it
    service.permissions().create(
        fileId=file_id,
        body={"type": "anyone", "role": "reader"},
    ).execute()

    url = f"https://drive.google.com/uc?id={file_id}"
    if verbose:
        print(f"    [Drive] Uploaded {filename} → {url}")

    return url


def download_image(drive_url: str, verbose: bool = False) -> bytes:
    """
    Download an image from a Google Drive URL.
    Used by the Reference Interpreter to analyse reference images.

    Args:
        drive_url: Google Drive URL (https://drive.google.com/... or https://drive.google.com/uc?id=...)
        verbose: Print progress.

    Returns:
        Image bytes.
    """
    try:
        import requests
    except ImportError:
        raise RuntimeError("requests is required. Run: pip install requests")

    # Normalise Drive URL to direct download format
    if "drive.google.com/file/d/" in drive_url:
        file_id = drive_url.split("/file/d/")[1].split("/")[0]
        download_url = f"https://drive.google.com/uc?export=download&id={file_id}"
    elif "id=" in drive_url:
        download_url = drive_url.replace("uc?", "uc?export=download&")
    else:
        download_url = drive_url

    if verbose:
        print(f"    [Drive] Downloading: {download_url}")

    response = requests.get(download_url, timeout=30)
    response.raise_for_status()
    return response.content
