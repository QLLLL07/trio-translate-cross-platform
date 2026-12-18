"""Build version metadata.

The default values describe a source checkout.  The GitHub Actions workflow
regenerates this file before packaging with the exact version, commit and
release tag, so installed builds can display and compare their build record
without needing Git at runtime.
"""

VERSION = "1.0.0"
COMMIT = ""
CHANNEL = "source"
RELEASE_TAG = "source"
