"""Two-layer Copy-on-Write configuration store backed by ``imgui_kit.LayeredConfigStore``."""

from __future__ import annotations

from pathlib import Path

from imgui_kit import (
    DEFAULT_LOCAL_DIR_NAME,
    LayeredConfigStore,
    deep_merge_dicts,
    merge_table_list,
    read_toml_dict,
)

ENV_CONFIG_DIR = "KEYDECK_CONFIG_DIR"


class ConfigStore(LayeredConfigStore):
    """KeyDeck specialization of ``LayeredConfigStore`` defaulting to ``KEYDECK_CONFIG_DIR``."""

    @classmethod
    def resolve(
        cls,
        repo_dir: Path | str,
        *,
        cli_config_dir: str | Path | None = None,
        env_var: str | None = ENV_CONFIG_DIR,
        local_dir_name: str = DEFAULT_LOCAL_DIR_NAME,
    ) -> "ConfigStore":
        base = LayeredConfigStore.resolve(
            repo_dir,
            cli_config_dir=cli_config_dir,
            env_var=env_var,
            local_dir_name=local_dir_name,
        )
        return cls(base.repo_dir, base.user_dir, local_dir_name=local_dir_name)

    @classmethod
    def single_dir(cls, configs_dir: Path | str) -> "ConfigStore":
        p = Path(configs_dir).resolve()
        return cls(p, p)

    def handlers_search_dirs(self) -> list[Path]:
        """Return search directories for custom Python handler scripts (local override first)."""
        if self.is_direct_repo_mode:
            return [self.repo_dir]
        return [self.user_dir, self.repo_dir]


__all__ = [
    "ENV_CONFIG_DIR",
    "DEFAULT_LOCAL_DIR_NAME",
    "ConfigStore",
    "read_toml_dict",
    "deep_merge_dicts",
    "merge_table_list",
]
