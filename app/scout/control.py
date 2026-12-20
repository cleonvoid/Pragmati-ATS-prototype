"""One-command recovery, called inside the isolated app."""

import sys

from app.scout.main import reset

if __name__ == "__main__":
    reset(sys.argv[1] == "empty")
    print("Synthetic requests reset")
