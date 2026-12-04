"""실행 서버나 실제 DB 없이 OpenAPI를 생성하거나 최신 여부를 확인한다."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from app.main import app  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    path = ROOT / "docs" / "openapi.yaml"
    content = yaml.safe_dump(app.openapi(), allow_unicode=True, sort_keys=False)
    if args.check:
        if not path.is_file() or path.read_text(encoding="utf-8") != content:
            raise SystemExit("docs/openapi.yaml is out of date")
    else:
        path.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    main()
