from __future__ import annotations

from datetime import date
import json
import subprocess
import sys

import pytest
import yaml

from accel_amadeus import (
    AmadeusAccelSource,
    AmadeusCatalog,
    CatalogError,
    convert_catalog,
    convert_catalog_directory,
    convert_catalog_file,
)
from accelerator_core.utils.xcom_utils import DirectXcomPropsResolver
from accelerator_core.workflow.accel_data_models import IngestSourceDescriptor
from hew_model.jsonld import jsonld_graph


@pytest.fixture
def daymet_catalog():
    return {
        "data_sources": [
            {
                "id": "amadeus:source/daymet",
                "producer_institution": "Oak Ridge National Laboratory",
                "homepage": "https://daymet.ornl.gov/",
                "license_spdx": "CC0-1.0",
                "doi": "10.3334/ORNLDAAC/2129",
            }
        ],
        "grid_definitions": [
            {
                "id": "amadeus:grid/daymet_1km",
                "name": "daymet_1km",
                "crs": "EPSG:9802",
                "resolution_x": 1000.0,
                "resolution_y": 1000.0,
                "resolution_unit": "m",
                "n_columns": 7814,
                "n_rows": 8075,
                "origin_x": -4560750.0,
                "origin_y": 4984500.0,
            }
        ],
        "products": [
            {
                "id": "amadeus:product/daymet_v4_daily",
                "name": "daymet_v4_daily",
                "label": "Daymet V4 daily weather",
                "description": "Gridded daily weather for North America.",
                "data_source": "amadeus:source/daymet",
                "product_version": "4 R1",
                "data_genre": ["meteorology", "climate"],
                "spatial_support_type": "model_grid_cell",
                "grid_definition": "amadeus:grid/daymet_1km",
                "crs": "EPSG:9802",
                "native_spatial_resolution_descriptor": "1 km",
                "native_spatial_resolution_m": 1000.0,
                "temporal_resolution": "daily",
                "temporal_alignment": "interval",
                "day_boundary_convention": "utc_midnight",
                "calendar": "daymet_365",
                "temporal_coverage_start": "1980-01-01",
                "license_spdx": "CC0-1.0",
                "access_url": "https://example.org/daymet",
                "native_format": "netcdf4_cf",
            }
        ],
        "product_variables": [
            {
                "id": "amadeus:pvar/daymet.tmax",
                "product": "amadeus:product/daymet_v4_daily",
                "canonical_variable": "amadeus:var/air_temperature_daily_maximum",
                "native_name": "tmax",
                "label": "Daymet daily maximum temperature",
                "native_units_ucum": "Cel",
                "aggregation_method": "maximum",
                "aggregation_window_iso": "P1D",
                "cf_cell_methods": "time: maximum",
            }
        ],
        "canonical_variables": [
            {
                "id": "amadeus:var/air_temperature_daily_maximum",
                "name": "air_temperature_daily_maximum",
                "label": "Daily maximum air temperature",
                "units_ucum": "Cel",
                "value_data_type": "continuous_numeric",
                "default_aggregation_method": "maximum",
                "description": "Canonical maximum air temperature variable.",
            }
        ],
    }


def test_catalog_products_convert_to_geospatial_jsonld(daymet_catalog):
    document = convert_catalog(daymet_catalog)[0]

    assert document["@type"] == "GeospatialResource"
    assert document["id"] == "amadeus:product/daymet_v4_daily"
    assert document["resource_type"] == "geospatial_dataset"
    assert document["coordinate_reference_system_uri"] == "epsg:9802"
    assert document["grid_definition"]["id"] == "amadeus:grid/daymet_1km"
    assert "origin_x" not in document["grid_definition"]
    assert document["spatial_support"]["support_type"] == "model_grid_cell"
    assert document["quantitative_spatial_resolution"] == {
        "@type": "QuantitativeSpatialResolution",
        "resolution_value": 1000.0,
        "resolution_unit": "m",
        "resolution_axis": "nominal",
    }
    assert document["temporal_support"]["calendar"] == "daymet_365"
    assert document["temporal_coverage"] == "1980-01-01"
    assert "variable_deliveries" not in document
    assert document["environmental_variables"][0]["id"].startswith("amadeus:var/")
    assert document["environmental_variables"][0]["name"] == (
        "air_temperature_daily_maximum"
    )
    assert document["data_dictionary"]["variables"][0]["id"].startswith(
        "amadeus:var/"
    )
    assert document["data_dictionary"]["variables"][0]["unit"] == "Cel"
    assert document["distributions"][0]["format"] == "netcdf4_cf"
    assert document["related_resources"] == ["amadeus:source/daymet"]
    assert jsonld_graph(document)


def test_dataset_resource_class_maps_common_fields(daymet_catalog):
    document = convert_catalog(
        daymet_catalog, resource_class="DatasetResource"
    )[0]

    assert document["@type"] == "DatasetResource"
    assert document["resource_type"] == "dataset"
    assert document["data_dictionary"]["source_resource"] == document["id"]
    assert "spatial_support" not in document
    assert jsonld_graph(document)


def test_unknown_product_source_is_an_error(daymet_catalog):
    daymet_catalog["products"][0]["data_source"] = "amadeus:source/missing"

    with pytest.raises(CatalogError, match="unknown data source"):
        convert_catalog(daymet_catalog)


def test_grid_support_requires_grid(daymet_catalog):
    daymet_catalog["products"][0].pop("grid_definition")

    with pytest.raises(CatalogError, match="requires a grid_definition"):
        convert_catalog(daymet_catalog)


def test_jsonld_is_valid_json(daymet_catalog):
    document = convert_catalog(daymet_catalog)[0]
    assert json.loads(json.dumps(document)) == document


def test_local_midnight_requires_source_timezone(daymet_catalog):
    daymet_catalog["products"][0]["day_boundary_convention"] = "local_midnight"

    with pytest.raises(CatalogError, match="local_midnight requires timezone"):
        convert_catalog(daymet_catalog)


def test_yaml_parsed_dates_are_preserved(daymet_catalog):
    daymet_catalog["products"][0]["temporal_coverage_start"] = date(1980, 1, 1)

    document = convert_catalog(daymet_catalog)[0]

    assert document["temporal_coverage"] == "1980-01-01"


def test_yaml_file_conversion(daymet_catalog, tmp_path):
    source = tmp_path / "catalog.yaml"
    source.write_text(yaml.safe_dump(daymet_catalog), encoding="utf-8")

    documents = convert_catalog_file(source)

    assert len(documents) == 1
    assert documents[0]["@type"] == "GeospatialResource"


def test_catalog_utility_class_exposes_converter(daymet_catalog, tmp_path):
    source = tmp_path / "catalog.yaml"
    source.write_text(yaml.safe_dump(daymet_catalog), encoding="utf-8")

    assert AmadeusCatalog.load(source) == daymet_catalog
    assert AmadeusCatalog.convert_file(source) == convert_catalog_file(source)


def test_amadeus_source_emits_wrapped_record_per_yaml_file(daymet_catalog, tmp_path):
    source_dir = tmp_path / "catalogs"
    source_dir.mkdir()
    for filename in ("first.yaml", "nested/second.yml"):
        source = source_dir / filename
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(yaml.safe_dump(daymet_catalog), encoding="utf-8")

    descriptor = IngestSourceDescriptor()
    descriptor.ingest_identifier = "amadeus-test-run"
    descriptor.ingest_type = "amadeus"
    descriptor.schema_version = "1.0"
    descriptor.submitter_name = "Catalog test"
    source = AmadeusAccelSource(
        descriptor,
        DirectXcomPropsResolver(
            temp_files_supported=False,
            temp_files_location=None,
        ),
    )

    payload = source.ingest_single(str(source_dir), {})

    assert payload.ingest_successful
    assert len(payload.payload) == 2
    assert [item["data"]["id"] for item in payload.payload] == [
        "amadeus:product/daymet_v4_daily",
        "amadeus:product/daymet_v4_daily",
    ]
    assert all(
        item["technical_metadata"]["original_source_identifier"] == source_file
        for item, source_file in zip(
            payload.payload, ("first.yaml", "nested/second.yml")
        )
    )
    assert all(
        "resources" not in item["data"] and "source_file" not in item["data"]
        for item in payload.payload
    )
    assert payload.payload[0]["submission"]["submitter_name"] == "Catalog test"
    assert (
        payload.payload[0]["technical_metadata"]["original_source_type"]
        == "amadeus_catalog_yaml"
    )
    assert (
        payload.payload[0]["technical_metadata"]["target_schema_type"] == "amadeus"
    )
    assert payload.payload[0]["technical_metadata"]["data_checksum"].startswith(
        "sha256:"
    )


def test_amadeus_source_ingests_one_yaml_file(daymet_catalog, tmp_path):
    source_dir = tmp_path / "catalogs"
    source_file = source_dir / "nested" / "catalog.yaml"
    source_file.parent.mkdir(parents=True)
    source_file.write_text(yaml.safe_dump(daymet_catalog), encoding="utf-8")

    descriptor = IngestSourceDescriptor()
    descriptor.ingest_identifier = "amadeus-single-file-test"
    descriptor.ingest_type = "amadeus"
    descriptor.schema_version = "1.0"
    source = AmadeusAccelSource(
        descriptor,
        DirectXcomPropsResolver(
            temp_files_supported=False,
            temp_files_location=None,
        ),
    )

    payload = source.ingest_single(
        str(source_file), {"catalog_directory": str(source_dir)}
    )

    assert payload.ingest_successful
    assert len(payload.payload) == 1
    assert payload.payload[0]["data"]["id"] == "amadeus:product/daymet_v4_daily"
    assert descriptor.ingest_item_id == (
        "nested/catalog.yaml:amadeus:product/daymet_v4_daily"
    )
    assert descriptor.ingest_link == str(source_dir)


def test_amadeus_source_emits_one_record_per_resource_in_yaml(daymet_catalog, tmp_path):
    source_file = tmp_path / "catalog.yaml"
    second_product = dict(daymet_catalog["products"][0])
    second_product["id"] = "amadeus:product/daymet_v4_monthly"
    second_product["name"] = "daymet_v4_monthly"
    daymet_catalog["products"].append(second_product)
    source_file.write_text(yaml.safe_dump(daymet_catalog), encoding="utf-8")

    descriptor = IngestSourceDescriptor()
    descriptor.ingest_identifier = "amadeus-multiple-resources-test"
    source = AmadeusAccelSource(
        descriptor,
        DirectXcomPropsResolver(
            temp_files_supported=False,
            temp_files_location=None,
        ),
    )

    payload = source.ingest_single(str(source_file), {})

    assert payload.ingest_successful
    assert [item["data"]["id"] for item in payload.payload] == [
        "amadeus:product/daymet_v4_daily",
        "amadeus:product/daymet_v4_monthly",
    ]
    assert all("resources" not in item["data"] for item in payload.payload)


def test_directory_merges_source_and_product_yaml(daymet_catalog, tmp_path):
    source_dir = tmp_path / "catalog_sources"
    source_dir.mkdir()
    (source_dir / "source.yaml").write_text(
        yaml.safe_dump({"data_sources": daymet_catalog["data_sources"]}),
        encoding="utf-8",
    )
    product_catalog = {
        key: value
        for key, value in daymet_catalog.items()
        if key != "data_sources"
    }
    (source_dir / "product.yaml").write_text(
        yaml.safe_dump(product_catalog), encoding="utf-8"
    )

    documents = convert_catalog_directory(source_dir)

    assert len(documents) == 1
    assert documents[0]["id"] == "amadeus:product/daymet_v4_daily"


def test_cli_writes_jsonld(daymet_catalog, tmp_path):
    source = tmp_path / "catalog.yaml"
    output = tmp_path / "catalog.json"
    source.write_text(yaml.safe_dump(daymet_catalog), encoding="utf-8")

    subprocess.run(
        [
            sys.executable,
            "-m",
            "accel_amadeus",
            str(source),
            "--output",
            str(output),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    assert json.loads(output.read_text(encoding="utf-8"))[0]["@type"] == (
        "GeospatialResource"
    )
