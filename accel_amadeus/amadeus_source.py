"""Accelerator source for Amadeus catalog YAML directories."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
from typing import Any

import yaml

from accelerator_core.schema.models.base_model import create_timestamped_log
from accelerator_core.schema.templates.template_processor import AccelTemplateProcessor
from accelerator_core.utils.xcom_utils import XcomPropsResolver
from accelerator_core.workflow.accel_data_models import SynchType
from accelerator_core.workflow.accel_source_ingest import (
    AccelIngestComponent,
    IngestPayload,
    IngestSourceDescriptor,
)

from accel_amadeus.catalog import (
    AmadeusCatalog,
    CatalogError,
    ResourceClass,
)


class AmadeusAccelSource(AccelIngestComponent):
    """Convert each YAML file into one Accelerator ingest record."""

    def __init__(
        self,
        ingest_source_descriptor: IngestSourceDescriptor,
        xcom_props_resolver: XcomPropsResolver,
        *,
        resource_class: ResourceClass = "GeospatialResource",
    ) -> None:
        super().__init__(ingest_source_descriptor, xcom_props_resolver)
        if resource_class not in ("DatasetResource", "GeospatialResource"):
            raise CatalogError(f"Unsupported HEW resource class: {resource_class}")
        self.resource_class = resource_class
        self.template_processor = AccelTemplateProcessor()

    @staticmethod
    def parse_directory(
        identifier: str | Path,
        *,
        resource_class: ResourceClass = "GeospatialResource",
    ) -> list[dict[str, Any]]:
        """Return one converted resource structure per YAML file in a directory."""
        directory = Path(identifier)
        if not directory.is_dir():
            raise CatalogError(f"Catalog directory does not exist: {directory}")

        files = sorted(
            path
            for path in directory.rglob("*")
            if path.is_file() and path.suffix.lower() in {".yaml", ".yml"}
        )
        if not files:
            raise CatalogError(f"No YAML catalog files found in {directory}")

        return [
            AmadeusAccelSource.parse_file(
                path,
                source_file=path.relative_to(directory).as_posix(),
                resource_class=resource_class,
            )
            for path in files
        ]

    @staticmethod
    def parse_file(
        identifier: str | Path,
        *,
        source_file: str | None = None,
        resource_class: ResourceClass = "GeospatialResource",
    ) -> dict[str, Any]:
        """Return one converted resource structure for a YAML file."""
        path = Path(identifier)
        if not path.is_file() or path.suffix.lower() not in {".yaml", ".yml"}:
            raise CatalogError(f"Catalog YAML file does not exist: {path}")

        try:
            resources = AmadeusCatalog.convert_file(
                path, resource_class=resource_class
            )
        except (CatalogError, yaml.YAMLError) as exc:
            raise CatalogError(f"Unable to convert {path}: {exc}") from exc
        return {
            "source_file": source_file or path.name,
            "resources": resources,
        }

    def _wrap_record(
        self,
        resource: dict[str, Any],
        source_file: str,
        source_path: Path,
        extract_date: str,
    ) -> dict[str, Any]:
        descriptor = self.ingest_source_descriptor
        checksum = hashlib.sha256(source_path.read_bytes()).hexdigest()
        return self.template_processor.render_generic(
            resource,
            submission={
                "submitter_name": descriptor.submitter_name or "",
                "submitter_email": descriptor.submitter_email or "",
                "submitter_comment": "",
            },
            technical_metadata={
                "created": extract_date,
                "modified": extract_date,
                "verified": "",
                "data_checksum": f"sha256:{checksum}",
                "target_schema_type": descriptor.ingest_type or "",
                "target_schema_version": descriptor.schema_version or "",
                "original_source_type": "amadeus_catalog_yaml",
                "original_source_identifier": source_file,
                "original_source_link": str(source_path),
                "additional_data": [],
                "history": [
                    create_timestamped_log(
                        f"ingest from landing zone: {source_path}"
                    ).to_dict()
                ],
                "dissemination_endpoints": [],
            },
        )

    def synch(
        self,
        synch_type: SynchType,
        identifier: str,
        additional_parameters: dict[str, Any],
    ) -> list[IngestPayload]:
        """Ingest the supplied catalog directory through the source workflow."""
        if synch_type not in (SynchType.SOURCE, SynchType.CATALOG):
            raise CatalogError(f"Unsupported synchronization type: {synch_type}")
        return [self.ingest_single(identifier, additional_parameters)]

    def ingest_single(
        self, identifier: str, additional_parameters: dict[str, Any]
    ) -> IngestPayload:
        """Ingest a YAML file or every YAML file in a supplied directory."""
        source_path = Path(identifier)
        if source_path.is_file():
            directory = Path(
                additional_parameters.get("catalog_directory", source_path.parent)
            )
            try:
                relative_path = source_path.relative_to(directory).as_posix()
            except ValueError as exc:
                raise CatalogError(
                    f"Catalog YAML file {source_path} is outside {directory}"
                ) from exc
            records = [
                self.parse_file(
                    source_path,
                    source_file=relative_path,
                    resource_class=self.resource_class,
                )
            ]
        else:
            directory = source_path
            records = self.parse_directory(
                directory, resource_class=self.resource_class
            )

        extract_date = datetime.now(timezone.utc).isoformat()
        self.ingest_source_descriptor.submit_date = (
            self.ingest_source_descriptor.submit_date or extract_date
        )
        self.ingest_source_descriptor.ingest_link = str(directory)

        ingest_payload = IngestPayload(self.ingest_source_descriptor)
        for file_record in records:
            record_path = (
                source_path
                if source_path.is_file()
                else directory / file_record["source_file"]
            )
            for resource in file_record["resources"]:
                wrapped_record = self._wrap_record(
                    resource,
                    file_record["source_file"],
                    record_path,
                    extract_date,
                )
                self.report_individual(
                    ingest_payload,
                    f"{file_record['source_file']}:{resource['id']}",
                    wrapped_record,
                )
        ingest_payload.ingest_successful = True
        return ingest_payload
