"""Convert Amadeus catalog manifests to HEW Data Commons JSON-LD."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Literal

import yaml
from jsonschema import Draft7Validator, FormatChecker
from linkml.generators.jsonschemagen import JsonSchemaGenerator

from hew_model.amadeus import validate_amadeus_metadata
from hew_model.jsonld import SCHEMA_PATH, to_jsonld


ResourceClass = Literal["DatasetResource", "GeospatialResource"]


class CatalogError(ValueError):
    """Raised when a catalog manifest cannot be mapped to the HEW model."""


class AmadeusCatalog:
    """Stateless helpers for loading and converting Amadeus catalog manifests."""

    @staticmethod
    def load(path: str | Path) -> dict[str, Any]:
        return load_catalog(path)

    @staticmethod
    def convert(
        catalog: Mapping[str, Any],
        *,
        resource_class: ResourceClass = "GeospatialResource",
    ) -> list[dict[str, Any]]:
        return convert_catalog(catalog, resource_class=resource_class)

    @staticmethod
    def convert_file(
        path: str | Path,
        *,
        resource_class: ResourceClass = "GeospatialResource",
    ) -> list[dict[str, Any]]:
        return convert_catalog_file(path, resource_class=resource_class)

    @staticmethod
    def convert_directory(
        path: str | Path,
        *,
        resource_class: ResourceClass = "GeospatialResource",
    ) -> list[dict[str, Any]]:
        return convert_catalog_directory(path, resource_class=resource_class)


def load_catalog(path: str | Path) -> dict[str, Any]:
    """Load an Amadeus catalog YAML manifest."""
    with Path(path).open(encoding="utf-8") as stream:
        catalog = yaml.safe_load(stream)
    if not isinstance(catalog, dict):
        raise CatalogError("Catalog YAML must contain a mapping at its root")
    return catalog


def convert_catalog_file(
    path: str | Path,
    *,
    resource_class: ResourceClass = "GeospatialResource",
) -> list[dict[str, Any]]:
    """Load a catalog manifest and convert its products to JSON-LD."""
    return convert_catalog(load_catalog(path), resource_class=resource_class)


def convert_catalog_directory(
    path: str | Path,
    *,
    resource_class: ResourceClass = "GeospatialResource",
) -> list[dict[str, Any]]:
    """Merge YAML manifests in a directory and convert their products."""
    directory = Path(path)
    if not directory.is_dir():
        raise CatalogError(f"Catalog directory does not exist: {directory}")

    files = sorted(
        file
        for file in directory.rglob("*")
        if file.is_file() and file.suffix.lower() in {".yaml", ".yml"}
    )
    if not files:
        raise CatalogError(f"No YAML catalog files found in {directory}")

    sections = (
        "data_sources",
        "grid_definitions",
        "products",
        "canonical_variables",
        "product_variables",
    )
    merged: dict[str, list[dict[str, Any]]] = {section: [] for section in sections}
    seen: dict[str, dict[str, dict[str, Any]]] = {
        section: {} for section in sections
    }
    for file in files:
        catalog = load_catalog(file)
        for section in sections:
            for entity in _entities(catalog, section):
                entity_id = _required_string(entity, "id", f"{file}:{section}")
                previous = seen[section].get(entity_id)
                if previous is not None and previous != entity:
                    raise CatalogError(
                        f"Conflicting {section} identifier {entity_id!r} in {file}"
                    )
                if previous is None:
                    seen[section][entity_id] = entity
                    merged[section].append(entity)
    return convert_catalog(merged, resource_class=resource_class)


def convert_catalog(
    catalog: Mapping[str, Any],
    *,
    resource_class: ResourceClass = "GeospatialResource",
) -> list[dict[str, Any]]:
    """Convert all products in a catalog manifest to validated HEW JSON-LD."""
    if not isinstance(catalog, Mapping):
        raise CatalogError("Catalog must be a mapping")
    if resource_class not in ("DatasetResource", "GeospatialResource"):
        raise CatalogError(f"Unsupported HEW resource class: {resource_class}")

    products = _index_entities(catalog, "products")
    sources = _index_entities(catalog, "data_sources")
    grids = _index_entities(catalog, "grid_definitions")
    canonical_variables = _index_entities(catalog, "canonical_variables")
    product_variables = _entities(catalog, "product_variables")

    variables_by_product: dict[str, list[dict[str, Any]]] = {
        product_id: [] for product_id in products
    }
    for variable in product_variables:
        variable_id = _required_string(variable, "id", "product_variables entry")
        product_id = _required_string(variable, "product", variable_id)
        if product_id not in products:
            raise CatalogError(
                f"Product variable {variable_id!r} references unknown product "
                f"{product_id!r}"
            )
        variables_by_product[product_id].append(variable)


    documents = []
    for product_id, product in products.items():
        source_id = _required_string(product, "data_source", product_id)
        if source_id not in sources:
            raise CatalogError(
                f"Product {product_id!r} references unknown data source {source_id!r}"
            )
        document = _map_product(
            product,
            sources[source_id],
            grids,
            variables_by_product[product_id],
            canonical_variables,
            resource_class,
        )
        _validate_resource(document, resource_class)

        documents.append(to_jsonld(document, class_name=resource_class))
    return documents


def _entities(catalog: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    value = catalog.get(key, [])
    if not isinstance(value, list):
        raise CatalogError(f"Catalog field {key!r} must be a list")
    entities = []
    for index, entity in enumerate(value):
        if not isinstance(entity, dict):
            raise CatalogError(f"Catalog field {key!r}[{index}] must be a mapping")
        entities.append(entity)
    return entities


def _index_entities(
    catalog: Mapping[str, Any], key: str
) -> dict[str, dict[str, Any]]:
    indexed = {}
    for index, entity in enumerate(_entities(catalog, key)):
        entity_id = _required_string(entity, "id", f"{key}[{index}]")
        if entity_id in indexed:
            raise CatalogError(f"Duplicate identifier {entity_id!r} in {key!r}")
        indexed[entity_id] = entity
    return indexed


def _required_string(entity: Mapping[str, Any], key: str, context: str) -> str:
    value = entity.get(key)
    if not isinstance(value, str) or not value.strip():
        raise CatalogError(f"{context} requires a non-empty string {key!r}")
    return value.strip()


def _map_product(
    product: Mapping[str, Any],
    source: Mapping[str, Any],
    grids: Mapping[str, Mapping[str, Any]],
    variables: list[dict[str, Any]],
    canonical_variables: Mapping[str, Mapping[str, Any]],
    resource_class: ResourceClass,
) -> dict[str, Any]:
    product_id = _required_string(product, "id", "product")
    result: dict[str, Any] = {
        "id": product_id,
        "resource_type": (
            "geospatial_dataset"
            if resource_class == "GeospatialResource"
            else "dataset"
        ),
    }

    _copy_first(product, result, "title", "label", "name")
    _copy_if_present(product, result, "description", "description")
    _copy_first(product, result, "url", "access_url")
    if "url" not in result:
        _copy_if_present(source, result, "url", "homepage")
    _copy_if_present(product, result, "keywords", "data_genre")
    _copy_if_present(product, result, "spatial_coverage", "spatial_extent_descriptor")

    license_value = product.get("license_spdx", source.get("license_spdx"))
    if isinstance(license_value, str) and license_value.strip():
        result["license"] = license_value.strip()

    doi = product.get("doi", source.get("doi"))
    if isinstance(doi, str) and doi.strip():
        doi = doi.strip()
        result["identifiers"] = [f"doi:{doi}"]
        result["same_as"] = [_doi_uri(doi)]

    result["related_resources"] = [_required_string(source, "id", "data source")]

    start = _temporal_text(product.get("temporal_coverage_start"))
    end = _temporal_text(product.get("temporal_coverage_end"))
    if start and end:
        result["temporal_coverage"] = f"{start}/{end}"
    elif start:
        result["temporal_coverage"] = start
    elif end:
        result["temporal_coverage"] = f"/{end}"

    canonical_by_product = _canonical_variables_for_product(
        variables, canonical_variables
    )
    if canonical_by_product:
        result["data_dictionary"] = _data_dictionary(
            product, variables, canonical_variables
        )

    if resource_class == "GeospatialResource":
        _map_distribution(product, result)
        _copy_if_present(
            product,
            result,
            "spatial_resolution",
            "native_spatial_resolution_descriptor",
        )
        _map_geospatial_fields(product, grids, result)
        if canonical_by_product:
            result["environmental_variables"] = [
                _map_environmental_variable(
                    canonical,
                    next(
                        (
                            variable
                            for variable in variables
                            if variable.get("canonical_variable") == canonical["id"]
                        ),
                        {},
                    ),
                    product,
                )
                for canonical in canonical_by_product
            ]

    return result


def _map_geospatial_fields(
    product: Mapping[str, Any],
    grids: Mapping[str, Mapping[str, Any]],
    result: dict[str, Any],
) -> None:
    support_type = product.get("spatial_support_type")
    if isinstance(support_type, str) and support_type.strip():
        spatial_support: dict[str, Any] = {"support_type": support_type.strip()}
        crs = _crs(product.get("crs"))
        if crs:
            spatial_support["coordinate_reference_system_uri"] = crs
            result["coordinate_reference_system_uri"] = crs

        resolution = product.get("native_spatial_resolution_descriptor")
        if isinstance(resolution, str) and resolution.strip():
            spatial_support["spatial_resolution"] = resolution.strip()

        quantitative_resolution = product.get("native_spatial_resolution_m")
        if quantitative_resolution is not None:
            if (
                isinstance(quantitative_resolution, bool)
                or not isinstance(quantitative_resolution, (int, float))
                or quantitative_resolution <= 0
            ):
                raise CatalogError(
                    f"Product {result['id']!r} has an invalid "
                    "native_spatial_resolution_m"
                )
            result["quantitative_spatial_resolution"] = {
                "resolution_value": quantitative_resolution,
                "resolution_unit": "m",
                "resolution_axis": "nominal",
            }

        grid_id = product.get("grid_definition")
        grid = None
        if isinstance(grid_id, str):
            grid = grids.get(grid_id)
            if grid is None:
                raise CatalogError(
                    f"Product {result['id']!r} references unknown grid {grid_id!r}"
                )
        elif isinstance(grid_id, dict):
            grid = grid_id
        elif grid_id is not None:
            raise CatalogError(
                f"Product {result['id']!r} has an invalid grid_definition"
            )

        if support_type.strip() in {"raster_grid_cell", "model_grid_cell"} and grid is None:
            raise CatalogError(
                f"Product {result['id']!r} requires a grid_definition for "
                f"{support_type!r} support"
            )
        if grid is not None:
            result["grid_definition"] = _map_grid(grid, result["id"])
        result["spatial_support"] = spatial_support

    temporal_resolution = product.get("temporal_resolution")
    if isinstance(temporal_resolution, str) and temporal_resolution.strip():
        temporal_support: dict[str, Any] = {
            "temporal_resolution": temporal_resolution.strip()
        }
        for key in (
            "temporal_alignment",
            "day_boundary_convention",
            "calendar",
            "timezone",
        ):
            _copy_if_present(product, temporal_support, key, key)
        result["temporal_support"] = temporal_support
    for key in ("update_cadence_iso", "typical_latency_iso"):
        _copy_if_present(product, result, key, key)

    bbox_wkt = product.get("spatial_extent_bbox_wkt")
    if isinstance(bbox_wkt, str) and bbox_wkt.strip():
        geometry: dict[str, Any] = {"wkt": bbox_wkt.strip()}
        crs = _crs(product.get("crs"))
        if crs:
            geometry["coordinate_reference_system_uri"] = crs
        result["spatial_extent"] = {"geometry": geometry}



def _map_distribution(product: Mapping[str, Any], result: dict[str, Any]) -> None:
    access_url = product.get("access_url")
    native_format = product.get("native_format")
    license_value = result.get("license")
    if not any((access_url, native_format, license_value)):
        return

    product_id = _required_string(product, "id", "product")
    suffix = hashlib.sha256(product_id.encode("utf-8")).hexdigest()[:10]
    distribution: dict[str, Any] = {"id": f"HEWRES:amadeus_distribution_{suffix}"}
    _copy_if_present(product, distribution, "url", "access_url")
    _copy_if_present(product, distribution, "format", "native_format")
    _copy_if_present(product, distribution, "license", "license_spdx")
    result["distributions"] = [distribution]


def _map_grid(grid: Mapping[str, Any], product_id: str) -> dict[str, Any]:
    grid_id = _required_string(grid, "id", f"grid for product {product_id!r}")
    result: dict[str, Any] = {"id": grid_id}
    _copy_first(grid, result, "name", "name", "label")
    crs = _crs(grid.get("crs"))
    if crs:
        result["coordinate_reference_system_uri"] = crs

    for key in (
        "srid",
        "grid_mapping_name",
        "proj_string",
        "resolution_x",
        "resolution_y",
        "resolution_unit",
        "n_columns",
        "n_rows",
        "vertical_level_type",
        "vertical_level_unit",
        "vertical_levels",
    ):
        _copy_if_present(grid, result, key, key)

    if (
        "origin_x" in grid
        and "origin_y" in grid
        and isinstance(grid.get("row_direction"), str)
        and grid["row_direction"].strip()
    ):
        result["origin_x"] = grid["origin_x"]
        result["origin_y"] = grid["origin_y"]
        result["row_direction"] = grid["row_direction"].strip()
    return result


def _canonical_variables_for_product(
    variables: list[dict[str, Any]],
    canonical_variables: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for variable in variables:
        variable_id = _required_string(variable, "id", "product variable")
        canonical_id = _required_string(
            variable, "canonical_variable", variable_id
        )
        if canonical_id in seen:
            continue
        seen.add(canonical_id)
        canonical = canonical_variables.get(canonical_id)
        if canonical is None:
            canonical = {
                "id": canonical_id,
                "name": canonical_id.rsplit("/", 1)[-1],
            }
        result.append(canonical)
    return result


def _map_environmental_variable(
    canonical: Mapping[str, Any],
    delivery: Mapping[str, Any],
    product: Mapping[str, Any],
) -> dict[str, Any]:
    canonical_id = _required_string(canonical, "id", "canonical variable")
    result: dict[str, Any] = {"id": canonical_id}
    _copy_if_present(canonical, result, "name", "name")
    _copy_if_present(canonical, result, "title", "label")
    _copy_if_present(canonical, result, "description", "description")
    _copy_if_present(canonical, result, "unit", "units_ucum")
    _copy_if_present(canonical, result, "data_type", "value_data_type")

    aggregation = canonical.get("default_aggregation_method")
    if aggregation is None:
        aggregation = delivery.get("aggregation_method")
    if isinstance(aggregation, str) and aggregation.strip():
        result["aggregation_method"] = aggregation.strip()

    temporal_support: dict[str, Any] = {
        key: product[key]
        for key in (
            "temporal_resolution",
            "temporal_alignment",
            "day_boundary_convention",
            "calendar",
            "timezone",
        )
        if product.get(key) is not None
    }
    window = delivery.get("aggregation_window_iso")
    if isinstance(window, str) and window.strip():
        temporal_support["aggregation_window"] = window.strip()
    alignment = delivery.get("temporal_alignment", product.get("temporal_alignment"))
    if isinstance(alignment, str) and alignment.strip():
        temporal_support["temporal_alignment"] = alignment.strip()
    if temporal_support:
        result["temporal_support"] = temporal_support
    return result


def _data_dictionary(
    product: Mapping[str, Any],
    variables: list[dict[str, Any]],
    canonical_variables: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    product_id = _required_string(product, "id", "product")
    suffix = hashlib.sha256(product_id.encode("utf-8")).hexdigest()[:10]
    title = product.get("label") or product.get("name") or product_id
    dictionary: dict[str, Any] = {
        "id": f"HEWDD:amadeus_{suffix}",
        "title": f"{title} data dictionary",
        "source_resource": product_id,
        "variables": [],
    }
    for canonical in _canonical_variables_for_product(
        variables, canonical_variables
    ):
        item = {
            "id": _required_string(canonical, "id", "canonical variable"),
        }
        _copy_if_present(canonical, item, "name", "name")
        _copy_if_present(canonical, item, "title", "label")
        _copy_if_present(canonical, item, "description", "description")
        _copy_if_present(canonical, item, "unit", "units_ucum")
        _copy_if_present(canonical, item, "data_type", "value_data_type")
        dictionary["variables"].append(item)
    return dictionary


def _copy_if_present(
    source: Mapping[str, Any],
    target: dict[str, Any],
    target_key: str,
    source_key: str,
) -> None:
    value = source.get(source_key)
    if value is not None and value != "":
        target[target_key] = value


def _copy_first(
    source: Mapping[str, Any],
    target: dict[str, Any],
    target_key: str,
    *source_keys: str,
) -> None:
    for source_key in source_keys:
        value = source.get(source_key)
        if value is not None and value != "":
            target[target_key] = value
            return


def _crs(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    match = re.fullmatch(r"EPSG:(\d+)", value, re.IGNORECASE)
    if match:
        return f"epsg:{match.group(1)}"
    return value


def _doi_uri(value: str) -> str:
    if value.startswith(("http://", "https://")):
        return value
    return f"https://doi.org/{value.removeprefix('doi:')}"


def _temporal_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (date,)):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise CatalogError(
        "temporal_coverage_start and temporal_coverage_end must be dates or strings"
    )


@lru_cache(maxsize=2)
def _hew_validator(resource_class: ResourceClass) -> Draft7Validator:

    schema_path = SCHEMA_PATH
    schema_class = resource_class
    if resource_class == "GeospatialResource":
        schema_path = SCHEMA_PATH.parent / "profiles" / "hew_amadeus.yaml"
        schema_class = "AmadeusGeospatialResource"

    schema = json.loads(JsonSchemaGenerator(str(schema_path)).serialize())
    schema["$ref"] = f"#/$defs/{schema_class}"
    return Draft7Validator(schema, format_checker=FormatChecker())


def _validate_resource(
    resource: Mapping[str, Any], resource_class: ResourceClass
) -> None:
    errors = sorted(
        _hew_validator(resource_class).iter_errors(resource),
        key=lambda error: list(error.absolute_path),
    )
    if errors:
        details = "; ".join(
            f"{'.'.join(map(str, error.absolute_path)) or '<root>'}: {error.message}"
            for error in errors
        )
        raise CatalogError(f"HEW {resource_class} validation failed: {details}")

    if resource_class == "GeospatialResource":

        semantic_errors = validate_amadeus_metadata(dict(resource))
        if semantic_errors:
            raise CatalogError(
                "HEW GeospatialResource semantic validation failed: "
                + "; ".join(semantic_errors)
            )
