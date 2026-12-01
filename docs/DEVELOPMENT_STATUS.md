# Development Status

Last updated: December 1, 2026

Current development phase: Windows desktop beta v1.0
Latest validated regression suite: 192 tests passed

## Development Principles

- Preserve all original media files.
- Perform AI inference locally.
- Maintain modular, readable and commented source code.
- Validate new components before bulk processing.
- Reuse successful processing results.
- Maintain persistent SQLite records.
- Never automatically delete original media.
- Never publish personal media or generated private data.
- Keep model weights and external binaries outside Git.
- Do not automatically discard visual duplicate candidates.
- Preserve uncertain and unsupported files for review.

## Completed Core Components

### Alpha v0.1 - Media Discovery

- Recursive filesystem scanning.
- Hidden and system file discovery.
- Hidden directory inventory.
- Legacy mobile phone and webcam formats.
- Image and video discovery.
- Configurable video size limits.
- Configurable directory exclusions.
- Persistent SQLite inventory.
- Periodic database checkpoints.
- Command-line interface.
- Real-world drive inventory verified.

### Alpha v0.2 - Exact Duplicates and Transfers

- Size-based duplicate candidate filtering.
- SHA-256 exact duplicate detection.
- Cross-drive matching.
- Persistent hash caching.
- Interrupted hashing recovery.
- Verified file copying.
- Destination capacity checks.
- Filename collision protection.
- Persistent transfer records.
- Interrupted transfer recovery.
- Original source files preserved.

### Alpha v0.3 - Sensitive Content Classification

- NudeNet 3.4.2, 320n model.
- Local ONNX Runtime CPU inference.
- Configurable detection thresholds.
- Sensitive, review, not_flagged and unprocessed outcomes.
- Persistent classification results.
- Exact duplicate result reuse.
- Classification policy versioning.
- Standard image decoding.
- HEIC/HEIF decoding.
- Camera RAW decoding.
- Real-world image processing verified.
- Encryption and access control are outside project scope.
- Videos remain unreviewed.

### Alpha v0.4 - Metadata

- Standalone ExifTool integration.
- Batched metadata extraction.
- Unicode filename support.
- Actual media-type identification.
- Capture date extraction.
- Date source and confidence tracking.
- Chronological directory recommendations.
- Persistent metadata results.
- Metadata cache reuse.
- Real-world metadata extraction verified.

### Alpha v0.5 - Visual Duplicate Detection

- 63-bit perceptual image hashing.
- Hamming distance comparison.
- Indexed similarity search.
- Persistent visual fingerprints.
- Exact duplicate fingerprint reuse.
- Persistent visual similarity relationships.
- Sensitive-content prerequisite gating.
- Changed-source detection.
- Low-detail image handling.
- 68 total regression tests passed.
- Large-scale matching performance remains unverified.

## Remaining Development Roadmap

### Alpha v0.6 - General AI Classification

Implement local CLIP image and text embeddings.
Support configurable semantic image categories.
Reuse embeddings across identical files.
Persist scores and classification results.
Support uncertain classifications.
Exclude sensitive and unprocessed images from general analysis.

### Alpha v0.7 - Facial Recognition

Evaluate OpenCV YuNet and SFace.
Detect faces and create local facial embeddings.
Group likely matching faces.
Support user-assigned identity labels.
Do not infer names automatically.

### Alpha v0.8 - Search and Captions

Implement natural-language image search.
Reuse CLIP image embeddings.
Evaluate a lightweight caption-generation model.
Persist searchable descriptions.

### Alpha v0.9 - Image Quality

Identify blurry, damaged and low-detail images.
Record image resolution and quality indicators.
Do not automatically delete low-quality images.

### Alpha v0.10 - Integrated Processing

Connect all processing components.
Implement batch orchestration.
Implement dry-run archive planning.
Apply consistent exclusions throughout the pipeline.
Validate destination storage capacity.
Select exact duplicate representatives.
Maintain mappings to all original source locations.
Implement deterministic archive destinations.
Separate sensitive and uncertain images.
Separate unreviewed videos.
Preserve unsupported media for review.
Recover interrupted operations.
Produce final migration and verification reports.

### Beta v1.0 - Graphical Interface

Provide drive and directory selection.
Provide configurable processing settings.
Provide processing progress and cancellation.
Provide review and search functionality.
Complete external-drive and end-to-end validation.

## Outstanding Validation and Technical Debt

- Sensitive-content accuracy and threshold calibration.
- Negative AI detections are not safety guarantees.
- Evaluate a complementary whole-image NSFW classifier.
- Improve transparent PNG handling.
- Multi-frame images remain unprocessed.
- Additional legacy image decoding as needed.
- Metadata identification is not full integrity validation.
- Date information can be incorrect or incomplete.
- Evaluate metadata warnings and ambiguous media formats.
- True media types must override extension-only assumptions.
- Metadata gating must be integrated into bulk classification.
- Visual similarity threshold calibration.
- Large-scale visual matching performance.
- Archive-wide storage capacity planning.
- External-drive filesystem compatibility.
- Interrupted transfer partial-file recovery.
- Preserve filesystem creation dates where practical.
- Complete end-to-end migration validation.
- Verify dependency and model redistribution licensing.
- Add an appropriate project license before formal release.
- Update application version reporting before release.

## Verification Policy

Distinguish implemented, unit-tested, integration-tested,
real-world-tested and migration-ready functionality.

Passing automated tests does not establish classification
accuracy or prove that all components work together at scale.

No full production migration has been authorized or completed.

## Alpha v0.6 - Persistent Semantic Analysis Checkpoint

- CLIP vision and text inference verified on CPU.
- 512-dimensional normalized embeddings.
- Configurable semantic category descriptions.
- Persistent content-based embedding storage.
- Persistent category rankings.
- Exact duplicate ranking reuse.
- New categories reuse existing image embeddings.
- Metadata and sensitive-content prerequisites enforced.
- Changed-source detection.
- 78 automated regression tests passed.

Remaining Alpha v0.6 work:
- Real-world semantic classification validation.
- Classification threshold and ambiguity evaluation.
- Save the validated Alpha v0.6 GitHub checkpoint.

## Alpha v0.6 - Real-World Validation Complete

- 78 automated regression tests passed in 4.171 seconds.
- 32 of 32 real-world image candidates processed successfully.
- Integrated ExifTool, NudeNet and CLIP processing verified.
- Total integrated processing time: 30.393 seconds.
- Average CLIP processing time: 0.403 seconds/image.
- Real-world CLIP processing rate: 2.48 images/sec.
- Average highest cosine similarity: 0.2476.
- Average top-two category margin: 0.0100.
- No processing errors.

Retain multiple category rankings rather than relying
exclusively on the highest-ranked category.

Classification accuracy remains uncalibrated.

Next development phase:
Alpha v0.7 - Local facial detection and grouping.

## Alpha v0.7 - Facial Analysis Validation

- 105 automated regression tests passed in 7.089 seconds.
- YuNet and SFace CPU inference operational.
- Persistent facial features and suggested person groups.
- Exact duplicate facial analysis reuse.
- Owner-confirmed labels preserved across regrouping.
- 40 real-world image candidates tested.
- 39 analyzed; 1 held for sensitive-content review.
- 14 faces detected across 7 photographs.
- 14 singleton groups; no matching faces established.
- Facial processing rate: 5.66 images/sec.
- Integrated processing time: 16.905 seconds.

Real-world detection is operational. Identity matching
accuracy and grouping thresholds remain uncalibrated.

Next phase: Alpha v0.8 natural-language image search.

## Owner Scope Revision - November 30, 2026

The primary purpose of this application is automated
media recovery, organization and archival storage.

It is not intended to become a comprehensive photo
management or browsing application.

Remove from current project scope:
- Natural-language image searching.
- AI-generated image captions.
- Additional caption-generation models.
- Dedicated semantic search interfaces.

Retain CLIP embeddings and semantic classification
for automatic directory categorization.

Retain facial grouping for person-based organization.

Prioritize:
- Organized physical directory structures.
- Reliable media classification.
- Duplicate separation.
- Sensitive-content separation.
- Chronological organization.
- Verified external-drive copying.
- Automated processing and interruption recovery.
- Simple graphical controls.

Alpha v0.7 checkpoint: e82f175
105 automated tests passed.

Revised remaining roadmap:
- Alpha v0.8: Image quality assessment.
- Alpha v0.9: Integrated processing and archive planning.
- Alpha v0.10: Automated migration and recovery.
- Beta v1.0: Simple graphical interface and final validation.

Immediate next task:
Implement image quality assessment using existing
OpenCV and shared image decoding components.

This owner decision supersedes previous roadmap
and next-task instructions.

## Alpha v0.8 - Image Quality Assessment

113 automated regression tests passed in 6.618 seconds.

Implemented persistent image quality assessment:
- Resolution and decoded dimensions.
- Laplacian-based sharpness.
- Brightness and contrast.
- Provisional quality flags.
- Exact duplicate measurement reuse.
- Source signature validation.

Quality indicators are advisory and never authorize deletion.

Next phase:
Alpha v0.9 - Integrated processing and archive planning.

All required standalone analysis engines are implemented.
Natural-language search and caption generation remain
outside the revised project scope.

Full pipeline integration, archive routing, capacity
planning and migration validation remain outstanding.

## Alpha v0.9 - Integrated Processing and Archive Planning

143 automated regression tests passed in 16.431 seconds.

Implemented and validated under controlled conditions:
- Seven-stage integrated analysis pipeline.
- Metadata-based media identification.
- Deterministic archive directory routing.
- Exact duplicate consolidation.
- SQLite-to-archive planning.
- Private JSON migration manifests.
- Destination filesystem validation.
- Storage capacity and allocation overhead calculations.
- Windows path safety and collision protection.
- Source and destination overlap protection.

Actual Windows volume information retrieval verified.

Next phase:
Alpha v0.10 - Automated migration and recovery.

Full-scale processing and physical archive migration
remain to be validated.

## Alpha v0.10 - Migration Execution and Verification

163 automated regression tests passed.

Implemented and tested:
- Persistent migration sessions.
- Manifest fingerprint protection.
- Windows destination volume binding.
- Existing verified transfer engine integration.
- Interrupted migration recovery.
- Repeat transfer protection.
- Independent physical archive audit.
- Missing and corrupted file detection.
- Exact duplicate reference verification.
- Unexpected archive file detection.
- Original source signature revalidation.

Controlled end-to-end physical archive creation verified.

Remaining work:
- Unified application commands.
- Consistent production source exclusions.
- Persistent analysis orchestration.
- Destination resume capacity checks.
- Concurrent execution protection.
- Private final migration reports.
- Simple graphical interface.
- Production pilot and full-scale migration.

No production migration has been performed.

## Owner Decision - Minimal Unattended Archival Utility

The application shall prioritize minimal user interaction
and automated media organization.

Required graphical controls:
- Source drive or folder selection.
- Destination drive or folder selection.
- Start / Resume.
- Stop Safely.
- Progress and operation status.
- Video size, facial-match minimum, and directory exclusions on the main screen.

Pressing Start authorizes automatic execution of:
1. Recursive media discovery, including hidden files.
2. Metadata extraction and filtering.
3. Exact duplicate detection.
4. Sensitive-content screening.
5. Visual duplicate detection.
6. Semantic categorization.
7. Facial analysis and grouping.
8. Image quality assessment.
9. Internal archive planning.
10. Destination safety and capacity verification.
11. Verified file copying.
12. Final archive integrity audit.

No mandatory migration preview.
No manual approval between processing stages.
No mandatory classification review before copying.

The application should request intervention only when
a significant problem prevents safe continuation.

Preserve all original source files.
Never overwrite unrelated destination files.
Retain uncertain classifications for later owner review.

Internal manifests and verification reports remain necessary
for reliability, accountability and interruption recovery.

The owner will manually reorganize archived files afterward
if desired.

This decision supersedes previous GUI and manual
preview requirements.

## Beta v1.0 Successive Archive Passes

185 automated regression tests passed.

Implemented:
- Minimal Tkinter interface and background workflow.
- Cooperative cancellation.
- Multiple source directories.
- Configurable maximum video file size.
- Existing archive content verification.
- Incremental migration planning and execution.
- Recognition of manually reorganized files.
- Multiple workflow jobs per archive destination.
- Multiple migration sessions per destination.
- Backward-compatible SQLite schema upgrades.
- Historical destination reservation.
- Discovery-only job supersession.
- Failed audit retry.

The graphical Start / Resume button coordinates
the complete workflow without mandatory previews
or intermediate manual approvals.

No additional models or dependencies required.

Remaining work:
- Production database backup before schema upgrade.
- Default source exclusion policy.
- Representative real-world pilot.
- Production-scale migration validation.

## Beta v1.0 Archive Browsing and Windows Fixes

- Renamed the app to Local Photo Organizer and added the creator byline.
- Removed year and month subfolders. Photo Dates.csv records the capture date,
  provenance, and confidence for each archived path.
- Added a previewable conversion for older audited first-pass archives, with
  an in-place migration journal and rollback command.
- Numbered person folders and added a configurable minimum of 1–100 other
  distinct photo matches. Qualifying people can appear in their numbered
  folders even when other faces are present in the image.
- Moved settings to the main window. The folder-only exclusion picker updates
  a visible, editable selection list.
- Added independent copies for confident subject and person matches after
  exact source deduplication. The completion summary reports these additional
  placements separately from skipped duplicates.
- Consolidated the studio and music categories into Hobbies and Activities.
- Suppressed ExifTool console windows during Windows metadata extraction.

Verification covered 192 automated tests, including independent placement
editing and incremental reuse. A completed 9,817-file pilot archive was
flattened and checked against its saved manifest. A separate sample verified
rollback. A Windows desktop-process check completed eight metadata batches
without a visible ExifTool console.

The next pilot will evaluate classification and face-match quality against
known photos. Windows installer packaging remains a separate step.
