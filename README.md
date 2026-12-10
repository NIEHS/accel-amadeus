# accel-amadeus

Parse Amadeus catalog YAML manifests and convert their products to HEW Data
Commons JSON-LD. Products map to `GeospatialResource` by default; pass
`resource_class="DatasetResource"` when a generic HEW dataset is required.
Serialization and structural validation use the pinned
`HEW_Catalog_Data_Model` schema.

```python
from accel_amadeus import convert_catalog_file

documents = convert_catalog_file("daymet.import.yaml")
```

For reusable conversion helpers, `AmadeusCatalog` provides `load`, `convert`,
`convert_file`, and `convert_directory` static methods.

Or write JSON-LD documents from the command line:

```console
python -m accel_amadeus daymet.import.yaml --output daymet.hew.json
python -m accel_amadeus catalog_sources/ --output catalog.hew.json
```

The directory form merges matching `data_sources`, `grid_definitions`,
`products`, and `product_variables` sections across YAML files. Each product
is emitted as a separate JSON-LD object in a JSON array. Product
identity, source attribution, rights, resolution, spatial/temporal support,
grids, and product variables are mapped where the HEW model has corresponding
slots. Source date coverage remains display text: the manifest does not declare
the boundary policy needed to create HEW's half-open datetime extents. Grid
origins are emitted only when the source also declares the row direction.
Geospatial products are validated against the HEW Amadeus profile and its
semantic checks; for example, `local_midnight` requires a source-declared
timezone, so incomplete records fail with an actionable validation error.

## Accelerator ingestion

`AmadeusAccelSource` reads a YAML file or a directory recursively and creates
one Accelerator generic record per YAML file. Each record's `data` contains the
relative source filename and the JSON-LD resources converted from that file;
submission and technical metadata are added by the source component. Unlike
the CLI directory conversion, source ingestion converts YAML files
independently, so each file must contain the catalog sections needed by its
products.

```python
from accel_amadeus import AmadeusAccelSource
from accelerator_core.utils.xcom_utils import DirectXcomPropsResolver
from accelerator_core.workflow.accel_data_models import IngestSourceDescriptor

descriptor = IngestSourceDescriptor()
descriptor.ingest_identifier = "airflow-run-id"
source = AmadeusAccelSource(
    descriptor,
    DirectXcomPropsResolver(temp_files_supported=False, temp_files_location=None),
)
payload = source.ingest_single("catalogs/", {})
```

## Open in PyCharm

Open the project root (`accel-amadeus-orig`) in PyCharm. Configure a Python 3.11+
interpreter in **Settings → Project → Python Interpreter**; the existing
`.venv` can be selected when available, or PyCharm can create a new virtual
environment. The project uses `pyproject.toml` for its dependencies and pytest
configuration, and the shared project settings mark `accel_amadeus` as source
and `tests` as test code.