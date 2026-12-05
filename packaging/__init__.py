"""Windows portable distribution and installer packaging tools for Flowdow."""

from packaging.assets import generate_flowdow_ico
from packaging.bundle import BundleConfig, BundleResult, build_portable_bundle, read_project_version
from packaging.embed_python import (
    DEFAULT_PYTHON_EMBED_VERSION,
    build_python_pth_content,
    embed_download_url,
    generate_sitecustomize_content,
)

__all__ = [
    "BundleConfig",
    "BundleResult",
    "DEFAULT_PYTHON_EMBED_VERSION",
    "build_portable_bundle",
    "build_python_pth_content",
    "embed_download_url",
    "generate_flowdow_ico",
    "generate_sitecustomize_content",
    "read_project_version",
]
