# Local Photo Organizer

Windows desktop beta v1.0

Created by Russell Carter

## Archive layout

Open a category such as `01 - Photographs/Animals and Pets` to view its
files together. `Photo Dates.csv` at the archive root records capture dates,
where they came from, and their confidence. Dates may be blank when unknown.

Exact source duplicates are filtered before organizing. A unique photograph
can receive independent copies in several folders when the person matches and
category evidence support each placement. For example, one photograph can
appear in Animals and Pets, People and Family, and multiple numbered person
folders. Videos and private-review media receive a single destination. The
estimated space includes all copies.

Set **Minimum Facial Matches To Be Considered For Separation** on the main
screen to a whole number from 1 to 100. A setting of 10 requires 10 other
distinct photographs. Qualifying suggestions use folders such as
`Person 1` and `Person 2`.

Choose **Exclude Directories** to add a folder to the visible exclusions list.
Repeat to add more folders or select entries and choose **Remove Exclusion**.

To preview the conversion of a verified first-pass archive made with the old
date folders, run `python -m src.archive_relayout "D:\Photo Archive"` from the
project with its Python environment. Add `--apply` to relocate the archived
files and write the date index without scanning the original sources. The
script saves a rollback journal beside the inventory. Use `--rollback`
before starting another archive job for that destination to restore the old
layout.

## Purpose

Discover, consolidate, categorize and organize large
personal photograph collections using local AI.

## Requirements

- Completely local processing.
- No paid AI services.
- Preserve all original source files.
- Verify all copied files.
- Support resumable batch processing.
- Maintain readable, modular source code.
- Keep personal data out of source control.

## Architecture

- src: Application source code
- models: Pretrained AI models
- config: Application configuration
- database: Persistent image inventory
- logs: Processing and error logs
- tests: Software validation
- docs: Technical documentation
- environment: Isolated Python environment

## Run from source on Windows

From the project root in PowerShell, with the Python environment, local model
files, and ExifTool installed in the locations listed in the
[architecture guide](docs/ARCHITECTURE.md), run:

```powershell
.\environment\Scripts\pythonw.exe -m src.archive_gui
```

Select one or more source folders and an archive destination. A new archive
starts in an empty folder. **Start / Resume** runs discovery, analysis, copying,
and verification. To continue an interrupted run, use the same selections
and settings. **Stop Safely** saves progress for the next run.

See [Development Status](docs/DEVELOPMENT_STATUS.md) for the beta change
history and verification results.

## Image Discovery Requirements

- Recursively scan user-selected drives and directories.
- Include hidden files and hidden directories.
- Include files and directories with System attributes.
- Record original file attributes.
- Preserve original attributes and permissions.
- Report inaccessible files and directories.
- Support configurable directory exclusions.
- Avoid circular scans caused by junctions and symbolic links.
- Never modify original source files.

## Sensitive Content Classification

- Perform all classification locally.
- Use pretrained NSFW image classification models.
- Support adjustable classification sensitivity.
- Separate flagged images into a designated directory.
- Separate uncertain classifications for manual review.
- Exclude flagged images from general thumbnails,
  facial recognition and caption generation by default.
- Encryption and access control are outside project scope.

## Public Repository Privacy

- Never commit personal photographs.
- Never commit personal filesystem inventories.
- Never commit facial embeddings or generated metadata.
- Never commit local configuration or processing logs.
- Use synthetic or appropriately licensed test images.
- Verify model and dependency redistribution licenses.

## Development Roadmap

- Alpha v0.1: Image discovery and inventory
- Alpha v0.2: Verified copying and exact duplicates
- Alpha v0.3: Sensitive content classification
- Alpha v0.4: Metadata and chronological organization
- Alpha v0.5: Visual duplicate detection
- Alpha v0.6: AI image classification
- Alpha v0.7: Facial recognition and clustering
- Alpha v0.8: Captions and natural-language search
- Alpha v0.9: Image quality assessment
- Alpha v0.10: Automated processing and recovery
- Beta v1.0: Graphical interface and workflow testing

Bulk consolidation must not begin until sensitive
content separation has been implemented and tested.

## Expanded Media Discovery Scope

- Discover photographs and video files.
- Support legacy mobile phone and webcam media formats.
- Include 3GP, 3G2, 3GPP and other historical video formats.
- Identify media candidates using case-insensitive extensions.
- Apply a configurable maximum individual video file size.
- Default maximum video size: 1 GiB.
- Support unlimited video size when explicitly selected.
- Do not apply the video size limit to images.
- Support configurable directory exclusions.
- Report skipped oversized videos and excluded directories.
- Preserve all original media files.
- Organize videos separately from photographs.
- Support exact duplicate detection for videos.
- Video content interpretation is outside the initial scope.
- Automated sensitive-content detection applies to images
  only; videos remain unreviewed.
- Maintain automated regression tests.
- Never publish personal media or inventories to GitHub.

Media discovery does not guarantee that a file is valid
or that its contents match its extension. File validation
will be implemented in a later processing stage.
