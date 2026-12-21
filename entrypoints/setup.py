"""PyInstaller entry point for the setup and uninstall.exe. See entrypoints/app.py for why."""

import sys

from okay_garmin.installer.gui import main

if __name__ == "__main__":
    sys.exit(main())
