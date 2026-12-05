"""PyInstaller bootstrap: import the engine as a package, not a loose script."""

from src.desktop_server import main


if __name__ == "__main__":
    main()
