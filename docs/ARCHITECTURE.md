# Application Architecture and Source Navigation

## Entry Points

main.py
    Primary command-line interface.
    Commands: scan, summary, hidden.

src/hash_inventory.py
    Persistent exact duplicate analysis.
    Run with: python -m src.hash_inventory

src/sensitive_inventory.py
    Persistent sensitive-content classification.
    Run with: python -m src.sensitive_inventory

src/metadata_inventory.py
    Persistent metadata extraction.
    Run with: python -m src.metadata_inventory

src/visual_inventory.py
    Persistent visual duplicate analysis.
    Run with: python -m src.visual_inventory

## Source Modules

src/file_types.py
    Supported image and video extensions.

src/scanner.py
    Recursive read-only media discovery.
    Filesystem attributes, exclusions and size filtering.

src/database.py
    Core SQLite schema and scan records.

src/duplicates.py
    SHA-256 hashing and duplicate candidate grouping.

src/hash_inventory.py
    Persistent file hashes and duplicate analysis.

src/file_transfer.py
    Independently verified file copying.
    No-overwrite publication and capacity safeguards.

src/transfer_inventory.py
    Persistent transfer tracking and recovery.

src/image_decoder.py
    Shared RGB image decoding.
    Pillow, pillow-heif and rawpy integration.

src/sensitive_classifier.py
    NudeNet inference and classification policy.

src/sensitive_inventory.py
    Persistent classification and duplicate-result reuse.

src/metadata.py
    ExifTool integration and date-selection logic.

src/metadata_inventory.py
    Persistent metadata extraction and reuse.

src/visual_duplicates.py
    Perceptual hashing and indexed similarity search.

src/visual_inventory.py
    Persistent visual fingerprints and match relationships.

## SQLite Tables

scan_runs
media_files
scan_issues
discovered_directories
media_hashes
hash_errors
media_transfers
sensitive_results
media_metadata
visual_fingerprints
visual_runs
visual_members
visual_matches

Additional module-specific tables are initialized as needed.

## Intended Production Pipeline

1. Discover media candidates.
2. Validate actual media formats and extract metadata.
3. Apply configured exclusions.
4. Identify exact duplicates.
5. Perform sensitive-content screening.
6. Perform general visual duplicate analysis.
7. Perform semantic AI classification.
8. Perform facial analysis on eligible photographs.
9. Generate searchable information and quality indicators.
10. Build a dry-run migration plan.
11. Verify destination capacity.
12. Execute verified file transfers.
13. Produce final inventory and transfer reports.

The complete production pipeline has not yet been implemented.

## Data and Dependency Locations

environment/ - isolated Python environment
models/ - downloaded AI models
database/ - private SQLite inventory
logs/ - private processing logs
tools/ - standalone executables
config/ - application settings
tests/ - automated regression tests
docs/ - project documentation

requirements.txt records the tested Python dependencies.

External binaries and downloaded models are installed
separately and excluded from source control.

## Testing

From the project root on Windows PowerShell:

.\environment\Scripts\python.exe -m unittest discover -s tests -v

Use synthetic fixtures and temporary directories.
Never include personal images in the public repository.

## Semantic Analysis Modules

src/semantic_classifier.py
    Local quantized CLIP vision and text inference.
    Image preprocessing and normalized embeddings.

src/semantic_inventory.py
    Persistent semantic embeddings and category rankings.
    Run with: python -m src.semantic_inventory

config/categories.json
    Editable semantic category descriptions.

Additional SQLite tables:
- semantic_embeddings
- semantic_results

## Facial Analysis Modules

src/face_analysis.py
    YuNet detection, SFace alignment and feature extraction.

src/face_inventory.py
    Persistent facial features and duplicate-result reuse.

src/face_grouping.py
    Representative-based facial similarity grouping.

src/person_inventory.py
    Persistent suggested groups and owner-confirmed labels.

Additional SQLite tables:
- face_sets
- face_results
- person_group_runs
- person_group_members
- person_group_sources
- person_labels

## Image Quality Modules

src/image_quality.py
    OpenCV-based image quality measurements.

src/quality_inventory.py
    Persistent quality measurements and result reuse.

Additional SQLite tables:
- quality_measurements
- quality_results

## Integrated Processing and Archive Modules

src/processing_pipeline.py
    Coordinates existing analysis engines.

src/archive_planner.py
    Deterministic physical archive routing.
    Exact duplicate consolidation and storage calculations.

src/archive_inventory.py
    Connects current SQLite results to archive planning.
    Produces private migration manifests.

src/destination_preflight.py
    Read-only filesystem and capacity validation.
    Destination path safety and collision checks.

## Migration Execution Modules

src/migration_session.py
    Manifest fingerprints and destination volume binding.

src/migration_execution.py
    Persistent migration execution and recovery.
    Reuses existing verified transfer records.

src/archive_audit.py
    Independent read-only physical archive verification.

Additional SQLite table:
- migration_sessions
