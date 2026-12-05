"""CLI entrypoint for building the portable Flowdow Windows distribution bundle."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from packaging.bundle import BundleConfig, build_portable_bundle
from packaging.embed_python import DEFAULT_PYTHON_EMBED_VERSION


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build portable Flowdow Windows bundle")
    parser.add_argument("--project-root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--output-dir", required=True, help="Output directory for portable bundle")
    parser.add_argument("--version", default=None, help="Explicit app version string")
    parser.add_argument("--python-version", default=DEFAULT_PYTHON_EMBED_VERSION)
    parser.add_argument("--embed-zip", default=None, help="Pre-downloaded Python embeddable zip")
    parser.add_argument("--embed-sha256", default=None, help="Expected SHA-256 of embed zip")
    parser.add_argument("--wheelhouse", default=None, help="Offline wheel directory for pip")
    parser.add_argument(
        "--tk-source-root", default=None, help="CPython root containing Lib/tkinter & tcl"
    )
    parser.add_argument("--nssm-path", default=None, help="Optional path to nssm.exe")
    parser.add_argument("--skip-pip", action="store_true")
    parser.add_argument("--skip-collectstatic", action="store_true")
    parser.add_argument("--skip-verify", action="store_true")
    args = parser.parse_args(argv)

    cfg = BundleConfig(
        project_root=Path(args.project_root),
        output_dir=Path(args.output_dir),
        version=args.version,
        python_version=args.python_version,
        embed_zip=Path(args.embed_zip) if args.embed_zip else None,
        embed_sha256=args.embed_sha256,
        wheelhouse=Path(args.wheelhouse) if args.wheelhouse else None,
        tk_source_root=Path(args.tk_source_root) if args.tk_source_root else None,
        nssm_path=Path(args.nssm_path) if args.nssm_path else None,
        install_deps=not args.skip_pip,
        run_collectstatic=not args.skip_collectstatic,
        verify_imports=not args.skip_verify,
    )
    result = build_portable_bundle(cfg)
    print(
        json.dumps(
            {
                "bundle_dir": str(result.bundle_dir),
                "version": result.version,
                "python_version": result.python_version,
                "file_count": result.file_count,
                "icon_path": str(result.icon_path),
                "manifest_path": str(result.manifest_path),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
