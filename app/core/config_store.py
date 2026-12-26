"""Two-layer Copy-on-Write configuration store (repo defaults + local user override).

Design:
- ``repo_dir`` (typically ``<repo>/configs``) is treated as read-only Git-tracked defaults.
- ``user_dir`` (default ``<repo>/configs.local``, gitignored) stores all runtime writes and
  per-machine overrides.
- Reads resolve ``user_dir/<rel>`` first, falling back to ``repo_dir/<rel>``.
- Writes always go to ``user_dir/<rel>`` so ``git pull`` never hits config merge conflicts.
- Override priority for ``user_dir``:
    1. CLI ``--config-dir <path>``
    2. Environment variable ``KEYDECK_CONFIG_DIR``
    3. Default ``<repo>/configs.local``
"""

from __future__ import annotations

import os
import shutil
import tomllib
from collections.abc import Collection
from pathlib import Path
from typing import Any

ENV_CONFIG_DIR = "KEYDECK_CONFIG_DIR"
DEFAULT_LOCAL_DIR_NAME = "configs.local"


def read_toml_dict(path: Path) -> dict[str, Any]:
    """Read a TOML file as a dict, returning ``{}`` if missing or invalid."""
    if not path.exists():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def deep_merge_dicts(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge two dicts (``override`` wins on leaf/non-dict collisions)."""
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge_dicts(out[k], v)
        else:
            out[k] = v
    return out


def merge_table_list(
    base_list: list[dict[str, Any]],
    override_list: list[dict[str, Any]],
    key_fn,
) -> list[dict[str, Any]]:
    """Merge two lists of TOML table dicts by ``key_fn``.

    Items with matching keys are replaced in-place by ``override_list``;
    new items from ``override_list`` are appended at the end.
    """
    result: list[dict[str, Any]] = [dict(x) for x in base_list if isinstance(x, dict)]
    index_by_key: dict[Any, int] = {}
    for idx, item in enumerate(result):
        k = key_fn(item)
        if k is not None:
            index_by_key[k] = idx

    for item in override_list:
        if not isinstance(item, dict):
            continue
        k = key_fn(item)
        if k is not None and k in index_by_key:
            result[index_by_key[k]] = deep_merge_dicts(result[index_by_key[k]], item)
        else:
            if k is not None:
                index_by_key[k] = len(result)
            result.append(dict(item))
    return result


def _expand_dir(raw: str | Path) -> Path:
    return Path(os.path.expandvars(str(raw))).expanduser().resolve()


class ConfigStore:
    """Layered configuration path resolver with Copy-on-Write semantics."""

    def __init__(self, repo_dir: Path | str, user_dir: Path | str | None = None) -> None:
        self.repo_dir = Path(repo_dir).resolve()
        if user_dir is None:
            self.user_dir = (self.repo_dir.parent / DEFAULT_LOCAL_DIR_NAME).resolve()
        else:
            self.user_dir = _expand_dir(user_dir)

    @classmethod
    def resolve(
        cls,
        repo_dir: Path | str,
        *,
        cli_config_dir: str | Path | None = None,
    ) -> ConfigStore:
        """Create a ``ConfigStore`` honoring CLI > ``KEYDECK_CONFIG_DIR`` > ``configs.local``."""
        repo = Path(repo_dir).resolve()
        if cli_config_dir is not None and str(cli_config_dir).strip():
            user = _expand_dir(cli_config_dir)
        else:
            env_val = os.environ.get(ENV_CONFIG_DIR, "").strip()
            if env_val:
                user = _expand_dir(env_val)
            else:
                user = (repo.parent / DEFAULT_LOCAL_DIR_NAME).resolve()
        return cls(repo_dir=repo, user_dir=user)

    @classmethod
    def single_dir(cls, configs_dir: Path | str) -> ConfigStore:
        """Direct single-directory store (useful for tests or explicit ``--config-dir configs``)."""
        p = Path(configs_dir).resolve()
        return cls(repo_dir=p, user_dir=p)

    @property
    def is_direct_repo_mode(self) -> bool:
        """True when ``user_dir`` points directly to ``repo_dir``."""
        return self.user_dir == self.repo_dir

    def ensure_user_dir(self) -> Path:
        self.user_dir.mkdir(parents=True, exist_ok=True)
        return self.user_dir

    @staticmethod
    def _norm_rel(rel_path: str | Path) -> Path:
        p = Path(rel_path)
        if p.is_absolute():
            raise ValueError(f"Expected relative config path, got absolute: {rel_path}")
        return p

    def user_path(self, rel_path: str | Path) -> Path:
        return self.user_dir / self._norm_rel(rel_path)

    def repo_path(self, rel_path: str | Path) -> Path:
        return self.repo_dir / self._norm_rel(rel_path)

    def read_path(self, rel_path: str | Path) -> Path:
        """Return ``user_dir/<rel>`` if it exists, else ``repo_dir/<rel>`` if it exists,
        else ``user_dir/<rel>`` (so first-run creation never writes into ``repo_dir``)."""
        rel = self._norm_rel(rel_path)
        u = self.user_dir / rel
        if u.exists():
            return u
        r = self.repo_dir / rel
        if r.exists():
            return r
        return u

    def read_pair(self, rel_path: str | Path) -> tuple[Path | None, Path | None]:
        """Return ``(repo_path_if_exists, user_path_if_exists)`` for two-layer merging."""
        rel = self._norm_rel(rel_path)
        r = self.repo_dir / rel
        if self.is_direct_repo_mode:
            return (r if r.exists() else None, None)
        u = self.user_dir / rel
        return (r if r.exists() else None, u if u.exists() else None)

    def write_path(self, rel_path: str | Path) -> Path:
        """Always return the writable path in ``user_dir``."""
        return self.user_dir / self._norm_rel(rel_path)

    def rel_path(self, path: Path | str) -> str:
        """Convert an absolute path inside ``user_dir`` or ``repo_dir`` to a POSIX relative path."""
        resolved = Path(path).resolve()
        for root in (self.user_dir, self.repo_dir):
            try:
                return resolved.relative_to(root).as_posix()
            except ValueError:
                continue
        raise ValueError(f"{resolved} is outside both {self.user_dir} and {self.repo_dir}")

    def is_overridden(self, rel_path: str | Path) -> bool:
        """True when a local override file exists in ``user_dir`` (and not in direct repo mode)."""
        if self.is_direct_repo_mode:
            return False
        return self.user_path(rel_path).exists()

    def has_repo_default(self, rel_path: str | Path) -> bool:
        return self.repo_path(rel_path).exists()

    def source_kind(self, rel_path: str | Path) -> str:
        """Return one of: ``'direct'``, ``'override'``, ``'local_only'``, ``'default'``, ``'missing'``."""
        if self.is_direct_repo_mode:
            return "direct" if self.repo_path(rel_path).exists() else "missing"
        in_user = self.user_path(rel_path).exists()
        in_repo = self.repo_path(rel_path).exists()
        if in_user and in_repo:
            return "override"
        if in_user:
            return "local_only"
        if in_repo:
            return "default"
        return "missing"

    def source_label(self, rel_path: str | Path) -> str:
        labels = {
            "direct": "仓库直编",
            "override": "已合并",
            "local_only": "仅本地",
            "default": "仓库默认",
            "missing": "未创建",
        }
        return labels[self.source_kind(rel_path)]

    def list_toml_files(
        self,
        *,
        subdir: str = "",
        recursive: bool = False,
        exclude_names: Collection[str] | None = None,
    ) -> list[tuple[str, Path]]:
        """Merge ``*.toml`` files from ``repo_dir`` and ``user_dir`` (``user_dir`` wins on collision).

        Returns a list of ``(rel_posix_from_config_root, resolved_read_path)`` sorted by
        case-insensitive relative path.
        """
        excl = {n.lower() for n in (exclude_names or ())}
        merged: dict[str, Path] = {}

        roots = [self.repo_dir] if self.is_direct_repo_mode else [self.repo_dir, self.user_dir]
        for root in roots:
            base = (root / subdir) if subdir else root
            if not base.exists():
                continue
            iterator = base.rglob("*.toml") if recursive else base.glob("*.toml")
            for p in iterator:
                if not p.is_file() or p.name.lower() in excl:
                    continue
                rel = p.relative_to(root).as_posix()
                merged[rel] = p.resolve()

        return sorted(merged.items(), key=lambda kv: kv[0].lower())

    def reset_to_default(self, rel_path: str | Path) -> tuple[bool, str]:
        """Delete the local override file so reading falls back to ``repo_dir``."""
        rel = self._norm_rel(rel_path)
        if self.is_direct_repo_mode:
            return False, "当前处于仓库直编模式，无需还原"
        u = self.user_dir / rel
        r = self.repo_dir / rel
        if not r.exists():
            return False, f"仓库中不存在默认模板 {rel.as_posix()}"
        if not u.exists():
            return False, f"{rel.as_posix()} 当前已在使用仓库默认配置"
        try:
            u.unlink()
        except OSError as exc:
            return False, f"删除本地覆盖失败: {exc}"
        return True, f"已还原 {rel.as_posix()} 为仓库默认配置"

    def sync_to_repo(self, rel_path: str | Path) -> tuple[bool, str]:
        """Copy the local override file back into ``repo_dir`` for Git committing."""
        rel = self._norm_rel(rel_path)
        if self.is_direct_repo_mode:
            return False, "当前已直接编辑仓库配置，无需同步"
        u = self.user_dir / rel
        if not u.exists():
            return False, f"本地覆盖目录中不存在 {rel.as_posix()}"
        r = self.repo_dir / rel
        try:
            r.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(u, r)
        except OSError as exc:
            return False, f"同步到仓库失败: {exc}"
        return True, f"已将 {rel.as_posix()} 同步回仓库 configs/"

    def handlers_search_dirs(self) -> list[Path]:
        """Ordered directories to search when importing ``py:handlers.xxx``."""
        if self.is_direct_repo_mode:
            return [self.repo_dir]
        return [self.user_dir, self.repo_dir]

    def display_user_dir(self) -> str:
        """Human-readable label for the active user config directory."""
        try:
            return self.user_dir.relative_to(self.repo_dir.parent).as_posix()
        except ValueError:
            return str(self.user_dir)
