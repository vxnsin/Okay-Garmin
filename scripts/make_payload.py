"""Pack the built app folder into the payload the setup carries.

    uv run python scripts/make_payload.py dist/Okay-Garmin build/payload.zip
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    source, target = Path(sys.argv[1]), Path(sys.argv[2])
    if not (source / "Okay-Garmin.exe").is_file():
        print(f"{source} does not contain Okay-Garmin.exe", file=sys.stderr)
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in source.rglob("*") if p.is_file())
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_LZMA) as archive:
        for path in files:
            archive.write(path, path.relative_to(source).as_posix())
    raw = sum(p.stat().st_size for p in files)
    print(f"{len(files)} files, {raw / 1e6:.1f} MB -> {target.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
