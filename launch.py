"""PyInstaller entry point (the package uses relative imports, so it cannot be the script itself)."""
from crosspost.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
