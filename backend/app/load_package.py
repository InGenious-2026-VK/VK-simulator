"""Load a dataset package (a folder with metadata.json and its files) into the Data Lake.

    python -m app.load_package                       # the Östergötland milk package
    python -m app.load_package path/to/folder [--private]

Owned by the platform admin (ADMIN_EMAIL). Public unless --private. If a
dataset with the same title exists, the package is added as a new version when
it has changed, and nothing happens when it hasn't.
"""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import func, select

from .config import settings
from .db import SessionLocal, init_db
from .orm import User
from .seed import MILK_PACKAGE, load_package


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    folder = Path(args[0]) if args else MILK_PACKAGE
    init_db()
    db = SessionLocal()
    try:
        admin = db.scalar(select(User).where(func.lower(User.email) == settings.admin_email.lower()))
        if admin is None:
            print(f"No admin account {settings.admin_email}; start the app once first.", file=sys.stderr)
            return 1
        ds = load_package(db, folder, admin, "private" if "--private" in argv else "public")
        print(f"Loaded {ds.title} as {ds.id} (version {ds.version})" if ds
              else "Already loaded and up to date; nothing to do.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
