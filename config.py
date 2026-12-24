"""Application configuration and shared form options."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATABASE = BASE_DIR / "database.db"
SECRET_KEY = os.environ.get(
    "SECRET_KEY",
    "borrowbuddy-development-key-change-before-deployment",
)

YEAR_OPTIONS = [
    f"{year}-{year + 4}"
    for year in range(2026, 2021, -1)
]

BRANCH_OPTIONS = [
    "IT",
    "AIML",
    "CSE",
    "ENTC",
    "OTHER"
]

CATEGORY_OPTIONS = [
    "Books",
    "Electronics",
    "Stationery",
    "Sports",
    "Other"
]

CONDITION_OPTIONS = [
    "New",
    "Like New",
    "Good",
    "Fair"
]



# Private identity-document storage (never served through /static).
UPLOAD_DIR = BASE_DIR / "private_uploads"
MAX_CONTENT_LENGTH = 5 * 1024 * 1024
ALLOWED_ID_EXTENSIONS = {"png", "jpg", "jpeg", "pdf"}
ADMIN_EMAIL = os.environ.get("BORROWBUDDY_ADMIN_EMAIL", "")
