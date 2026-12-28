"""Downloads the two models that read PDF pages. Runs while the image is built.

``python -m documind.parser.models FOLDER``. Exact revisions, so a changed upstream
file cannot alter a build.
"""

import sys
from pathlib import Path

from huggingface_hub import snapshot_download

LAYOUT = "docling-project/docling-layout-heron"
TABLES = "docling-project/docling-models"
_REVISIONS = {
    LAYOUT: "8f39ad3c0b4c58e9c2d2c84a38465abf757272d8",
    TABLES: "fc0f2d45e2218ea24bce5045f58a389aed16dc23",
}
_FILES = {
    LAYOUT: ["*.json", "model.safetensors"],
    TABLES: ["model_artifacts/tableformer/accurate/*"],
}


def main() -> None:
    for repository, revision in _REVISIONS.items():
        snapshot_download(
            repository,
            revision=revision,
            allow_patterns=_FILES[repository],
            local_dir=Path(sys.argv[1]) / repository.replace("/", "--"),
        )


if __name__ == "__main__":
    main()
