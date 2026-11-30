# Local AI Photo Organizer

Version: Alpha v0.1
Created: November 30, 2026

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

## Current Development Phase

Alpha v0.1 - Image discovery and inventory.

## Planned Features

- Recursive drive scanning
- Verified file copying
- Exact duplicate detection
- Metadata extraction
- Chronological organization
- Visual similarity detection
- AI image classification
- Facial recognition and clustering
- Natural-language image search
- Image quality assessment
- Graphical user interface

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
