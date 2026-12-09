"""Command-line entry point for Amadeus catalog conversion."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from accel_amadeus import (
    CatalogError,
    convert_catalog_directory,
    convert_catalog_file,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert Amadeus catalog YAML products to HEW JSON-LD."
    )
    parser.add_argument("input", help="Path to an Amadeus catalog YAML manifest")
    parser.add_argument(
        "--resource-class",
        choices=("DatasetResource", "GeospatialResource"),
        default="GeospatialResource",
        help="HEW resource class to emit (default: GeospatialResource)",
    )
    parser.add_argument(
        "--output",
        default="-",
        help="Output JSON file; use '-' for standard output (default)",
    )
    args = parser.parse_args()

    try:
        input_path = Path(args.input)
        converter = (
            convert_catalog_directory if input_path.is_dir() else convert_catalog_file
        )
        documents = converter(input_path, resource_class=args.resource_class)
        if args.output == "-":
            stream = sys.stdout
            json.dump(documents, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        else:
            with open(args.output, "w", encoding="utf-8") as stream:
                json.dump(documents, stream, indent=2, ensure_ascii=False)
                stream.write("\n")
    except (CatalogError, OSError, yaml.YAMLError) as error:
        parser.exit(2, f"accel-amadeus: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
