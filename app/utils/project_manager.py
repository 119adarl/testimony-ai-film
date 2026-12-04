"""Manage testimony project data on disk.

Provides listing, searching, exporting, cleanup, and comparison of
projects stored under ``app/data/projects/{uuid}/``.

CLI usage::

    python -m app.utils.project_manager list
    python -m app.utils.project_manager list --status rendered
    python -m app.utils.project_manager info <project-id>
    python -m app.utils.project_manager search "sample"
    python -m app.utils.project_manager cleanup --dry-run
    python -m app.utils.project_manager disk-usage
    python -m app.utils.project_manager export <project-id> output.zip
    python -m app.utils.project_manager compare <id-a> <id-b>
"""

from __future__ import annotations

import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_DEFAULT_BASE = Path(__file__).resolve().parent.parent / "data" / "projects"


class ProjectManager:
    """Manages testimony project data on disk."""

    def __init__(self, base_dir: str | Path = _DEFAULT_BASE) -> None:
        self._root = Path(base_dir).resolve()

    # ── helpers ───────────────────────────────────────────────────

    def _load_json(self, path: Path) -> dict[str, Any]:
        return json.loads(path.read_text(encoding="utf-8"))

    def _project_dir(self, project_id: str) -> Path:
        d = self._root / project_id
        if not d.is_dir():
            raise FileNotFoundError(f"Project not found: {project_id}")
        return d

    def _project_meta(self, project_dir: Path) -> dict[str, Any] | None:
        pf = project_dir / "project.json"
        if not pf.is_file():
            return None
        try:
            return self._load_json(pf)
        except (json.JSONDecodeError, OSError):
            return None

    def _scene_count(self, project_dir: Path) -> int:
        spec = project_dir / "filmspec.json"
        if not spec.is_file():
            return 0
        try:
            return len(self._load_json(spec).get("scenes", []))
        except (json.JSONDecodeError, OSError):
            return 0

    def _speaker_name(self, data: dict[str, Any], project_dir: Path) -> str | None:
        if data.get("speaker_name"):
            return data["speaker_name"]
        spec = project_dir / "filmspec.json"
        if spec.is_file():
            try:
                return self._load_json(spec).get("speaker_name")
            except (json.JSONDecodeError, OSError):
                pass
        return None

    def _dir_size_bytes(self, d: Path) -> int:
        return sum(f.stat().st_size for f in d.rglob("*") if f.is_file())

    def _hybrid_meta(self, data: dict[str, Any], project_dir: Path) -> dict[str, Any]:
        """Extract hybrid metadata from a project."""
        scene_types = data.get("scene_types")
        type_counts: dict[str, int] = {}
        if scene_types:
            from collections import Counter
            type_counts = dict(Counter(scene_types))

        mode = "hybrid" if data.get("hybrid_mode") else "animation"
        if scene_types and len(set(scene_types)) > 1:
            mode = "hybrid"

        return {
            "mode": mode,
            "scene_types": type_counts,
            "animation_ratio": data.get("animation_ratio"),
            "original_footage_ratio": data.get("original_footage_ratio"),
            "hybrid_profile": data.get("hybrid_profile", "balanced"),
            "color_grade": data.get("color_grade_applied"),
        }

    # ── public API ────────────────────────────────────────────────

    def list_projects(
        self,
        status: str | None = None,
        filter_mode: str | None = None,
    ) -> list[dict[str, Any]]:
        """List all projects with hybrid metadata.

        Args:
            status: Filter by status (case-insensitive).
            filter_mode: ``"hybrid"``, ``"animation"``, or ``"all"``
                (default).
        """
        results: list[dict[str, Any]] = []
        if not self._root.is_dir():
            return results

        for entry in sorted(self._root.iterdir()):
            if not entry.is_dir():
                continue
            data = self._project_meta(entry)
            if data is None:
                continue
            proj_status = data.get("status", "unknown")
            if status and proj_status.upper() != status.upper():
                continue

            hybrid = self._hybrid_meta(data, entry)

            if filter_mode and filter_mode != "all":
                if filter_mode == "hybrid" and hybrid["mode"] != "hybrid":
                    continue
                if filter_mode == "animation" and hybrid["mode"] != "animation":
                    continue

            size_bytes = self._dir_size_bytes(entry)

            results.append({
                "id": data.get("project_id", entry.name),
                "status": proj_status,
                "mode": hybrid["mode"],
                "speaker": self._speaker_name(data, entry),
                "scene_types": hybrid["scene_types"],
                "duration_s": data.get("total_film_duration_s"),
                "animation_ratio": hybrid["animation_ratio"],
                "disk_mb": round(size_bytes / (1024 * 1024), 2),
                "scene_count": self._scene_count(entry),
                "has_video": (entry / "final.mp4").is_file(),
                "trust_score": data.get("trust_index"),
                "hybrid_profile": hybrid["hybrid_profile"],
                "created_at": data.get("created_at"),
            })
        return results

    def get_project(self, project_id: str) -> dict[str, Any]:
        """Full project details including filmspec summary and paths."""
        d = self._project_dir(project_id)
        data = self._project_meta(d)
        if data is None:
            raise FileNotFoundError(f"project.json missing in {project_id}")

        filmspec: dict[str, Any] | None = None
        spec_path = d / "filmspec.json"
        if spec_path.is_file():
            try:
                filmspec = self._load_json(spec_path)
            except (json.JSONDecodeError, OSError):
                pass

        files = sorted(str(f.relative_to(d)) for f in d.rglob("*") if f.is_file())

        return {
            **data,
            "scene_count": self._scene_count(d),
            "has_video": (d / "final.mp4").is_file(),
            "speaker_name": self._speaker_name(data, d),
            "size_mb": round(self._dir_size_bytes(d) / (1024 * 1024), 2),
            "files": files,
            "filmspec": filmspec,
        }

    def search_projects(self, query: str) -> list[dict[str, Any]]:
        """Search projects by speaker name, transcript content, or status."""
        q = query.lower()
        results: list[dict[str, Any]] = []
        if not self._root.is_dir():
            return results

        for entry in sorted(self._root.iterdir()):
            if not entry.is_dir():
                continue
            data = self._project_meta(entry)
            if data is None:
                continue

            matched = False
            status = data.get("status", "")
            if q in status.lower():
                matched = True

            speaker = self._speaker_name(data, entry)
            if speaker and q in speaker.lower():
                matched = True

            if not matched:
                transcript = data.get("transcript_path", "")
                if transcript and q in transcript.lower():
                    matched = True

            if not matched:
                for name in ("transcript.txt",):
                    tf = entry / name
                    if tf.is_file():
                        try:
                            content = tf.read_text(encoding="utf-8", errors="replace")
                            if q in content.lower():
                                matched = True
                                break
                        except OSError:
                            pass

            if matched:
                results.append({
                    "project_id": data.get("project_id", entry.name),
                    "status": status,
                    "speaker_name": speaker,
                    "created_at": data.get("created_at"),
                    "scene_count": self._scene_count(entry),
                    "has_video": (entry / "final.mp4").is_file(),
                    "trust_score": data.get("trust_index"),
                })
        return results

    def delete_project(self, project_id: str, confirm: bool = False) -> bool:
        """Delete a project and all its artifacts.

        Requires ``confirm=True`` to prevent accidental deletion.
        """
        if not confirm:
            raise ValueError(
                "Pass confirm=True to delete. This is irreversible."
            )
        d = self._project_dir(project_id)
        shutil.rmtree(d, ignore_errors=True)
        return True

    _EXPORT_CORE_FILES = {
        "filmspec.json",
        "project.json",
        "build_manifest.json",
        "build_report.html",
        "build_report.json",
    }

    _EXPORT_ASSET_GLOBS = ["*.mp4", "*.srt", "*.vtt", "*.png", "*.jpg"]

    def export_project(
        self,
        project_id: str,
        output_path: str,
        include_assets: bool = True,
    ) -> str:
        """Export a project as a zip archive.

        Core files always included: filmspec.json, project.json,
        build_manifest.json, build_report.

        When ``include_assets=True`` (default): also includes
        final.mp4, subtitles.srt/vtt, and generated images.
        """
        d = self._project_dir(project_id)
        out = Path(output_path).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in sorted(d.rglob("*")):
                if not f.is_file():
                    continue

                rel = f.relative_to(d)
                is_core = rel.name in self._EXPORT_CORE_FILES
                is_asset = any(
                    f.suffix == ext.lstrip("*")
                    for ext in self._EXPORT_ASSET_GLOBS
                )

                if is_core or (include_assets and is_asset):
                    arcname = f"{project_id}/{rel}"
                    zf.write(f, arcname)

        return str(out)

    def cleanup_failed(self, dry_run: bool = True) -> list[str]:
        """Remove all FAILED projects.

        When ``dry_run=True`` (default), only lists what would be removed.
        """
        targets: list[str] = []
        if not self._root.is_dir():
            return targets

        for entry in sorted(self._root.iterdir()):
            if not entry.is_dir():
                continue
            data = self._project_meta(entry)
            if data and data.get("status", "").upper() == "FAILED":
                targets.append(entry.name)

        if not dry_run:
            for pid in targets:
                shutil.rmtree(self._root / pid, ignore_errors=True)

        return targets

    def cleanup_old(self, days: int = 30, dry_run: bool = True) -> list[str]:
        """Remove projects older than *days* days."""
        cutoff = datetime.now(timezone.utc).timestamp() - (days * 86400)
        targets: list[str] = []
        if not self._root.is_dir():
            return targets

        for entry in sorted(self._root.iterdir()):
            if not entry.is_dir():
                continue
            data = self._project_meta(entry)
            if data is None:
                continue
            created = data.get("created_at", "")
            if not created:
                continue
            try:
                ts = datetime.fromisoformat(
                    created.replace("Z", "+00:00")
                ).timestamp()
            except (ValueError, TypeError):
                continue
            if ts < cutoff:
                targets.append(entry.name)

        if not dry_run:
            for pid in targets:
                shutil.rmtree(self._root / pid, ignore_errors=True)

        return targets

    def cleanup_projects(
        self,
        keep_rendered: bool = True,
        older_than_days: int = 30,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Clean up old and failed projects.

        Args:
            keep_rendered: Skip projects with status RENDERED/PUBLISHED.
            older_than_days: Only delete projects older than this.
            dry_run: When True, only report what would be deleted.

        Returns:
            ``{"deleted": N, "freed_mb": X.X, "projects": [...]}``
        """
        cutoff = datetime.now(timezone.utc).timestamp() - (older_than_days * 86400)
        candidates: list[dict[str, Any]] = []
        freed = 0

        if not self._root.is_dir():
            return {"deleted": 0, "freed_mb": 0.0, "projects": []}

        keep_statuses = {"RENDERED", "PUBLISHED"} if keep_rendered else set()

        for entry in sorted(self._root.iterdir()):
            if not entry.is_dir():
                continue
            data = self._project_meta(entry)
            if data is None:
                continue

            status = (data.get("status") or "").upper()
            if status in keep_statuses:
                continue

            created = data.get("created_at", "")
            if not created:
                continue
            try:
                ts = datetime.fromisoformat(
                    created.replace("Z", "+00:00")
                ).timestamp()
            except (ValueError, TypeError):
                continue

            is_failed = status == "FAILED"
            is_old = ts < cutoff

            if is_failed or is_old:
                size = self._dir_size_bytes(entry)
                candidates.append({
                    "id": entry.name,
                    "status": status,
                    "reason": "failed" if is_failed else "old",
                    "size_mb": round(size / (1024 * 1024), 2),
                })
                freed += size

        if not dry_run:
            for c in candidates:
                shutil.rmtree(self._root / c["id"], ignore_errors=True)

        return {
            "deleted": len(candidates),
            "freed_mb": round(freed / (1024 * 1024), 2),
            "projects": candidates,
        }

    def disk_usage(self) -> dict[str, Any]:
        """Report disk usage by project."""
        projects: list[dict[str, Any]] = []
        total = 0
        if not self._root.is_dir():
            return {"total_mb": 0.0, "projects": projects}

        for entry in sorted(self._root.iterdir()):
            if not entry.is_dir():
                continue
            size = self._dir_size_bytes(entry)
            total += size
            projects.append({
                "id": entry.name,
                "size_mb": round(size / (1024 * 1024), 2),
                "has_video": (entry / "final.mp4").is_file(),
            })

        projects.sort(key=lambda p: p["size_mb"], reverse=True)
        return {
            "total_mb": round(total / (1024 * 1024), 1),
            "projects": projects,
        }

    def compare_projects(self, id_a: str, id_b: str) -> dict[str, Any]:
        """Compare two projects (e.g., two builds of the same testimony).

        Compares scene count/types, duration, fidelity scores,
        animation ratio, and narration coverage.
        """
        dir_a = self._project_dir(id_a)
        dir_b = self._project_dir(id_b)
        a = self._project_meta(dir_a) or {}
        b = self._project_meta(dir_b) or {}
        hybrid_a = self._hybrid_meta(a, dir_a)
        hybrid_b = self._hybrid_meta(b, dir_b)

        differences: list[str] = []

        sc_a = self._scene_count(dir_a)
        sc_b = self._scene_count(dir_b)
        if sc_a != sc_b:
            differences.append(f"Scene count: {sc_a} vs {sc_b}")

        if hybrid_a["scene_types"] != hybrid_b["scene_types"]:
            differences.append(
                f"Scene types: {hybrid_a['scene_types']} vs {hybrid_b['scene_types']}"
            )

        dur_a = a.get("total_film_duration_s")
        dur_b = b.get("total_film_duration_s")
        if dur_a is not None and dur_b is not None and dur_a > 0:
            pct = abs(dur_a - dur_b) / dur_a
            if pct > 0.02:
                differences.append(
                    f"Duration: {dur_a:.1f}s vs {dur_b:.1f}s ({pct:.1%} diff)"
                )

        ra = hybrid_a.get("animation_ratio")
        rb = hybrid_b.get("animation_ratio")
        if ra is not None and rb is not None and abs(ra - rb) > 0.01:
            differences.append(
                f"Animation ratio: {ra:.2f} vs {rb:.2f}"
            )

        ta = a.get("trust_index")
        tb = b.get("trust_index")
        if ta is not None and tb is not None and ta != tb:
            differences.append(f"Trust: {ta:.3f} vs {tb:.3f}")

        narr_cov_a = None
        narr_cov_b = None
        ic_a = a.get("integrity_check") or {}
        ic_b = b.get("integrity_check") or {}
        narr_cov_a = ic_a.get("coverage_percentage")
        narr_cov_b = ic_b.get("coverage_percentage")
        if narr_cov_a is not None and narr_cov_b is not None:
            if abs(narr_cov_a - narr_cov_b) > 1.0:
                differences.append(
                    f"Narration coverage: {narr_cov_a:.1f}% vs {narr_cov_b:.1f}%"
                )

        return {
            "project_a": id_a,
            "project_b": id_b,
            "identical": len(differences) == 0,
            "differences": differences,
            "summary": {
                "scene_count": [sc_a, sc_b],
                "duration_s": [dur_a, dur_b],
                "mode": [hybrid_a["mode"], hybrid_b["mode"]],
                "animation_ratio": [ra, rb],
                "trust_score": [ta, tb],
                "narration_coverage": [narr_cov_a, narr_cov_b],
                "disk_mb": [
                    round(self._dir_size_bytes(dir_a) / (1024 * 1024), 2),
                    round(self._dir_size_bytes(dir_b) / (1024 * 1024), 2),
                ],
            },
        }


# ── CLI ───────────────────────────────────────────────────────────


def _cli() -> None:  # noqa: C901
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        prog="python -m app.utils.project_manager",
        description="Manage testimony project data on disk.",
    )
    sub = parser.add_subparsers(dest="command")

    # list
    p_list = sub.add_parser("list", help="List projects")
    p_list.add_argument("--status", default=None)

    # info
    p_info = sub.add_parser("info", help="Show project details")
    p_info.add_argument("project_id")

    # search
    p_search = sub.add_parser("search", help="Search projects")
    p_search.add_argument("query")

    # cleanup
    p_clean = sub.add_parser("cleanup", help="Remove FAILED projects")
    p_clean.add_argument("--dry-run", action="store_true", default=True)
    p_clean.add_argument("--execute", action="store_true")

    # disk-usage
    sub.add_parser("disk-usage", help="Report disk usage")

    # export
    p_export = sub.add_parser("export", help="Export project as zip")
    p_export.add_argument("project_id")
    p_export.add_argument("output", help="Output zip path")
    p_export.add_argument("--no-video", action="store_true")

    # compare
    p_cmp = sub.add_parser("compare", help="Compare two projects")
    p_cmp.add_argument("id_a")
    p_cmp.add_argument("id_b")

    args = parser.parse_args()
    pm = ProjectManager()

    if args.command == "list":
        projects = pm.list_projects(status=args.status)
        print(f"Total: {len(projects)} projects")
        for p in projects:
            vid = "✓" if p.get("has_video") else " "
            trust = p.get("trust_score")
            trust_s = f"{trust:.2f}" if trust is not None else "  — "
            print(
                f"  {p['project_id'][:8]}  {p.get('status','?'):20s}  "
                f"scenes={p.get('scene_count',0):2d}  video={vid}  "
                f"trust={trust_s}  {p.get('speaker_name') or ''}"
            )

    elif args.command == "info":
        data = pm.get_project(args.project_id)
        print(json.dumps(data, indent=2, default=str))

    elif args.command == "search":
        results = pm.search_projects(args.query)
        print(f"Found: {len(results)} projects matching '{args.query}'")
        for p in results:
            print(f"  {p['project_id'][:8]}  {p.get('status','?')}  {p.get('speaker_name','')}")

    elif args.command == "cleanup":
        dry = not args.execute
        targets = pm.cleanup_failed(dry_run=dry)
        label = "Would remove" if dry else "Removed"
        print(f"{label}: {len(targets)} FAILED projects")
        for t in targets:
            print(f"  {t}")

    elif args.command == "disk-usage":
        usage = pm.disk_usage()
        print(f"Total: {usage['total_mb']:.1f} MB across {len(usage['projects'])} projects")
        for p in usage["projects"][:20]:
            vid = "✓" if p["has_video"] else " "
            print(f"  {p['id'][:8]}  {p['size_mb']:8.2f} MB  video={vid}")
        if len(usage["projects"]) > 20:
            print(f"  ... and {len(usage['projects']) - 20} more")

    elif args.command == "export":
        out = pm.export_project(
            args.project_id, args.output, include_video=not args.no_video,
        )
        print(f"Exported to: {out}")

    elif args.command == "compare":
        result = pm.compare_projects(args.id_a, args.id_b)
        print(json.dumps(result, indent=2, default=str))

    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    _cli()
