"""Run the live validation from a source checkout. Same as ``progecad-mcp validate``."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from progecad_mcp.validate_live import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
