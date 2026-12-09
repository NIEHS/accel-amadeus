from pathlib import Path

import pytest

from accel_amadeus import convert_catalog_file, load_catalog


CATALOGS_DIR = Path(__file__).parent / "resources" / "global_dataset_catalogs"


@pytest.mark.parametrize(
    ("filename", "expected_product_id"),
    [
        ("aqs.yaml", "amadeus:product/aqs_daily_88101"),
        ("drought.yaml", "amadeus:product/speibase_211_01month"),
    ],
)
def test_global_catalog_yaml_files_convert_to_hew_jsonld(
    filename: str, expected_product_id: str
) -> None:
    catalog_path = CATALOGS_DIR / filename

    catalog = load_catalog(catalog_path)
    documents = convert_catalog_file(
        catalog_path, resource_class="GeospatialResource"
    )

    assert catalog["data_sources"]
    assert catalog["products"]
    assert any(product["id"] == expected_product_id for product in catalog["products"])
    assert len(documents) == len(catalog["products"])
    assert all(document["@type"] == "GeospatialResource" for document in documents)
    assert any(document["id"] == expected_product_id for document in documents)
