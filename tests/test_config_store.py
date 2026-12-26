"""Unit tests for ConfigStore two-layer Copy-on-Write overlay and engine integration."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.clipboard.config import ClipItem, load_clips_merged, save_clips_delta
from app.clipboard.engine import ClipboardEngine
from app.core.config_store import ConfigStore, ENV_CONFIG_DIR
from app.core.enhancements_config import (
    HotstringEntry,
    load_enhancements_merged,
    save_enhancements_delta,
)
from app.core.toml_config import load_profile_merged
from app.launcher.config import FavoriteItem
from app.launcher.provider import LauncherEngine


class TestConfigStore(unittest.TestCase):
    def test_resolve_priority(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "configs"
            repo.mkdir()
            env_dir = root / "env_cfg"
            cli_dir = root / "cli_cfg"

            # 1. Default -> <repo>/configs.local
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(ENV_CONFIG_DIR, None)
                s = ConfigStore.resolve(repo)
                self.assertEqual(s.user_dir, (root / "configs.local").resolve())
                self.assertFalse(s.is_direct_repo_mode)

            # 2. Env var overrides default
            with mock.patch.dict(os.environ, {ENV_CONFIG_DIR: str(env_dir)}, clear=False):
                s = ConfigStore.resolve(repo)
                self.assertEqual(s.user_dir, env_dir.resolve())

                # 3. CLI overrides env var
                s_cli = ConfigStore.resolve(repo, cli_config_dir=cli_dir)
                self.assertEqual(s_cli.user_dir, cli_dir.resolve())

            # 4. Direct repo mode when CLI points to repo_dir
            s_direct = ConfigStore.resolve(repo, cli_config_dir=repo)
            self.assertTrue(s_direct.is_direct_repo_mode)

    def test_read_fallback_write_cow_reset_sync(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "configs"
            user = root / "configs.local"
            repo.mkdir()
            (repo / "commander").mkdir()

            (repo / "favorites.toml").write_text('# repo\n', encoding="utf-8")
            (repo / "commander" / "commands.toml").write_text('# repo cmd\n', encoding="utf-8")
            (repo / "commander" / "WinMergeU_menu.toml").write_text('# menu\n', encoding="utf-8")

            store = ConfigStore(repo, user)

            # Reads fall back to repo_dir when user_dir has no override
            self.assertEqual(store.read_path("favorites.toml"), (repo / "favorites.toml").resolve())
            self.assertEqual(store.source_kind("favorites.toml"), "default")
            self.assertFalse(store.is_overridden("favorites.toml"))

            # Missing file resolves to user_dir so first-run creation never touches repo_dir
            self.assertEqual(store.read_path("app.toml"), (user / "app.toml").resolve())
            self.assertEqual(store.source_kind("app.toml"), "missing")

            # Write to user_dir -> now read_path prefers user_dir
            dst = store.write_path("favorites.toml")
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text("# work pc\n", encoding="utf-8")
            self.assertEqual(store.read_path("favorites.toml"), dst.resolve())
            self.assertEqual(store.source_kind("favorites.toml"), "override")
            self.assertTrue(store.is_overridden("favorites.toml"))
            # Repo file untouched!
            self.assertEqual((repo / "favorites.toml").read_text(encoding="utf-8"), "# repo\n")

            # Local-only file
            work_prof = store.write_path("work.toml")
            work_prof.write_text("# work profile\n", encoding="utf-8")
            self.assertEqual(store.source_kind("work.toml"), "local_only")

            # list_toml_files merges repo + user, with user winning on collision
            listed = dict(store.list_toml_files(recursive=True))
            self.assertEqual(listed["favorites.toml"], dst.resolve())
            self.assertEqual(listed["work.toml"], work_prof.resolve())
            self.assertEqual(
                listed["commander/commands.toml"],
                (repo / "commander" / "commands.toml").resolve(),
            )
            self.assertEqual(
                listed["commander/WinMergeU_menu.toml"],
                (repo / "commander" / "WinMergeU_menu.toml").resolve(),
            )

            # sync_to_repo copies local override back to repo_dir
            ok, _ = store.sync_to_repo("favorites.toml")
            self.assertTrue(ok)
            self.assertEqual((repo / "favorites.toml").read_text(encoding="utf-8"), "# work pc\n")

            # reset_to_default removes local override and falls back to repo_dir
            ok, _ = store.reset_to_default("favorites.toml")
            self.assertTrue(ok)
            self.assertFalse(dst.exists())
            self.assertEqual(store.read_path("favorites.toml"), (repo / "favorites.toml").resolve())
            self.assertEqual(store.source_kind("favorites.toml"), "default")

    def test_launcher_and_clipboard_cow_never_mutate_repo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "configs"
            user = root / "configs.local"
            data = root / "data"
            repo.mkdir()
            (repo / "commander").mkdir()

            # Seed minimal repo files
            (repo / "launcher.toml").write_text('[launcher]\nhotkey = "pause"\nwidth = 760\n', encoding="utf-8")
            (repo / "favorites.toml").write_text(
                '[[groups]]\nid = "tools"\nname = "工具"\n\n[[items]]\nname = "RepoItem"\ncommand = "notepad.exe"\ngroup = "tools"\n',
                encoding="utf-8",
            )
            (repo / "commander" / "commands.toml").write_text(
                '[settings]\n\n[[commands]]\nname = "RepoCmd"\nkeyword = "rc"\nkeys = "ctrl+k"\n',
                encoding="utf-8",
            )
            (repo / "clipboard.toml").write_text('[clipboard]\ndock = "right"\nwidth = 440\n', encoding="utf-8")
            (repo / "clips.toml").write_text(
                '[[groups]]\nid = "common"\nname = "常用"\n\n[[clips]]\ntitle = "RepoClip"\ngroup = "common"\ncontent = "hello"\n',
                encoding="utf-8",
            )

            store = ConfigStore(repo, user)

            # Launcher loads from repo initially
            launcher = LauncherEngine(user, config_store=store)
            self.assertEqual(launcher.config.width, 760)
            self.assertEqual(len(launcher.favorites), 1)
            self.assertEqual(launcher.favorites[0].name, "RepoItem")
            self.assertGreaterEqual(launcher.commander.command_count, 1)

            # Mutate launcher config & save -> writes ONLY to configs.local
            launcher.config.width = 900
            launcher.save_config()
            self.assertTrue((user / "launcher.toml").exists())
            self.assertIn("width = 760", (repo / "launcher.toml").read_text(encoding="utf-8"))
            self.assertIn("width = 900", (user / "launcher.toml").read_text(encoding="utf-8"))

            # Reset to default -> reload_all picks repo value back up!
            ok, _ = store.reset_to_default("launcher.toml")
            self.assertTrue(ok)
            launcher.reload_all()
            self.assertEqual(launcher.config.width, 760)

            # Clipboard loads from repo initially, saves ONLY to configs.local
            clip = ClipboardEngine(user, data, config_store=store)
            self.assertEqual(clip.config.dock, "right")
            clip.config.dock = "left"
            clip.save_config()
            self.assertTrue((user / "clipboard.toml").exists())
            self.assertIn('dock = "right"', (repo / "clipboard.toml").read_text(encoding="utf-8"))
            self.assertIn('dock = "left"', (user / "clipboard.toml").read_text(encoding="utf-8"))

            # Reset clipboard.toml -> reload_all restores repo default
            ok, _ = store.reset_to_default("clipboard.toml")
            self.assertTrue(ok)
            clip.reload_all()
            self.assertEqual(clip.config.dock, "right")
            clip.store.close()

    def test_two_layer_toml_merge_and_delta_save(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "configs"
            user = root / "configs.local"
            data = root / "data"
            repo.mkdir()
            user.mkdir()
            (repo / "commander").mkdir()
            (user / "commander").mkdir()

            # 1. clips.toml: repo has 2 clips, local adds 1 new clip + overrides 1 repo clip
            (repo / "clips.toml").write_text(
                '[[groups]]\nid = "common"\nname = "常用"\n\n'
                '[[groups]]\nid = "work"\nname = "工作"\n\n'
                '[[clips]]\ntitle = "Path"\ngroup = "common"\ncontent = "C:\\\\home"\n\n'
                '[[clips]]\ntitle = "Divider"\ngroup = "common"\ncontent = "==="\n',
                encoding="utf-8",
            )
            (user / "clips.toml").write_text(
                '[[clips]]\ntitle = "Path"\ngroup = "common"\ncontent = "D:\\\\work"\n\n'
                '[[clips]]\ntitle = "WorkNote"\ngroup = "work"\ncontent = "work-only-snippet"\n',
                encoding="utf-8",
            )
            (repo / "clipboard.toml").write_text('[clipboard]\ndock = "right"\nwidth = 440\n', encoding="utf-8")
            (user / "clipboard.toml").write_text('[clipboard]\nwidth = 520\n', encoding="utf-8")

            store = ConfigStore(repo, user)
            clip = ClipboardEngine(user, data, config_store=store)
            # Scalar merge: dock from repo ("right"), width overridden by local (520)
            self.assertEqual(clip.config.dock, "right")
            self.assertEqual(clip.config.width, 520)
            # Clips merge: 2 groups from repo + 3 merged clips (Path overridden, Divider kept, WorkIP added)
            self.assertEqual(len(clip.groups), 2)
            by_title = {c.title: c for c in clip.clips}
            self.assertEqual(set(by_title.keys()), {"Path", "Divider", "WorkNote"})
            self.assertEqual(by_title["Path"].content, "D:\\work")
            self.assertEqual(by_title["Divider"].content, "===")
            self.assertEqual(by_title["WorkNote"].content, "work-only-snippet")

            # Delta save: adding a new clip via GUI writes ONLY diffs to configs.local/clips.toml
            clip.clips.append(ClipItem(title="Extra", group="work", content="extra-val"))
            clip.save_clips()
            local_text = (user / "clips.toml").read_text(encoding="utf-8")
            self.assertIn("WorkNote", local_text)
            self.assertIn("Extra", local_text)
            self.assertIn("D:\\\\work", local_text)
            self.assertNotIn("Divider", local_text)  # untouched repo clip NOT duplicated!
            clip.store.close()

            # 2. favorites.toml & commander/commands.toml merge
            (repo / "launcher.toml").write_text('[launcher]\nhotkey = "pause"\nwidth = 760\n', encoding="utf-8")
            (user / "launcher.toml").write_text('[launcher]\nwidth = 880\n', encoding="utf-8")
            (repo / "favorites.toml").write_text(
                '[[groups]]\nid = "tools"\nname = "工具"\n\n'
                '[[items]]\nname = "Notepad"\ncommand = "notepad.exe"\ngroup = "tools"\n',
                encoding="utf-8",
            )
            (user / "favorites.toml").write_text(
                '[[items]]\nname = "WorkPortal"\ncommand = "https://intranet"\ngroup = "tools"\n',
                encoding="utf-8",
            )
            (repo / "commander" / "commands.toml").write_text(
                '[settings]\n\n[[commands]]\nname = "RepoCmd"\nkeyword = "rc"\nkeys = "ctrl+k"\n',
                encoding="utf-8",
            )
            (user / "commander" / "commands.toml").write_text(
                '[[commands]]\nname = "LocalCmd"\nkeyword = "lc"\nkeys = "ctrl+l"\n',
                encoding="utf-8",
            )
            launcher = LauncherEngine(user, config_store=store)
            self.assertEqual(launcher.config.hotkey, "pause")
            self.assertEqual(launcher.config.width, 880)
            self.assertEqual({f.name for f in launcher.favorites}, {"Notepad", "WorkPortal"})
            self.assertEqual(launcher.commander.command_count, 2)

            # 3. enhancements.toml merge & delta save
            (repo / "enhancements.toml").write_text(
                '[layers]\nj_tap_ms = 300\n\n[[hotstrings.items]]\ntrigger = ";pd"\nreplacement = "import pandas as pd"\n',
                encoding="utf-8",
            )
            (user / "enhancements.toml").write_text(
                '[layers]\nj_tap_ms = 220\n\n[[hotstrings.items]]\ntrigger = ";wk"\nreplacement = "work-macro"\n',
                encoding="utf-8",
            )
            enh = load_enhancements_merged(repo / "enhancements.toml", user / "enhancements.toml")
            self.assertEqual(enh.j_tap_ms, 220)
            hs_map = {h.trigger: h.replacement for h in enh.hotstrings}
            self.assertEqual(hs_map[";pd"], "import pandas as pd")
            self.assertEqual(hs_map[";wk"], "work-macro")
            enh.hotstrings.append(HotstringEntry(";sig", "Best regards"))
            save_enhancements_delta(enh, repo / "enhancements.toml", user / "enhancements.toml")
            enh_local_txt = (user / "enhancements.toml").read_text(encoding="utf-8")
            self.assertIn(";wk", enh_local_txt)
            self.assertIn(";sig", enh_local_txt)
            self.assertNotIn(";pd", enh_local_txt)

            # 4. remote profile merge
            (repo / "default.toml").write_text(
                '[profile]\nname = "Base"\n\n[mappings]\n"1" = "ctrl+1"\n"2" = "ctrl+2"\n',
                encoding="utf-8",
            )
            (user / "default.toml").write_text(
                '[mappings]\n"2" = "alt+2"\n"3" = "alt+3"\n',
                encoding="utf-8",
            )
            prof = load_profile_merged(repo / "default.toml", user / "default.toml")
            self.assertEqual(prof.name, "Base")
            self.assertEqual(prof.mappings["1"], "ctrl+1")
            self.assertEqual(prof.mappings["2"], "alt+2")
            self.assertEqual(prof.mappings["3"], "alt+3")

    def test_per_item_source_routing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "configs"
            user = root / "configs.local"
            data = root / "data"
            repo.mkdir()
            user.mkdir()

            (repo / "clipboard.toml").write_text('[clipboard]\ndock = "right"\n', encoding="utf-8")
            (repo / "clips.toml").write_text(
                '[[groups]]\nid = "common"\nname = "常用"\n\n'
                '[[clips]]\ntitle = "Shared"\ngroup = "common"\ncontent = "repo-val"\n',
                encoding="utf-8",
            )
            (user / "clips.toml").write_text(
                '[[clips]]\ntitle = "Private"\ngroup = "common"\ncontent = "local-val"\n',
                encoding="utf-8",
            )

            store = ConfigStore(repo, user)
            clip = ClipboardEngine(user, data, config_store=store)
            by_t = {c.title: c for c in clip.clips}
            self.assertEqual(by_t["Shared"].source, "repo")
            self.assertEqual(by_t["Private"].source, "local")

            # 1. Add a new repo-targeted clip -> written to configs/clips.toml, NOT configs.local/clips.toml
            clip.clips.append(ClipItem(title="NewShared", group="common", content="shared-2", source="repo"))
            clip.save_clips()
            self.assertIn("NewShared", (repo / "clips.toml").read_text(encoding="utf-8"))
            self.assertNotIn("NewShared", (user / "clips.toml").read_text(encoding="utf-8"))

            # 2. Promote Private from local -> repo -> moves from configs.local to configs
            by_t["Private"].source = "repo"
            clip.save_clips()
            self.assertIn("Private", (repo / "clips.toml").read_text(encoding="utf-8"))
            self.assertFalse((user / "clips.toml").exists())  # no local items left -> clean removal!

            # 3. Override Shared locally (source="local") -> repo keeps original "repo-val", local gets "work-val"
            by_t["Shared"].content = "work-val"
            by_t["Shared"].source = "local"
            clip.save_clips()
            self.assertIn("repo-val", (repo / "clips.toml").read_text(encoding="utf-8"))
            self.assertIn("work-val", (user / "clips.toml").read_text(encoding="utf-8"))
            clip.store.close()


if __name__ == "__main__":
    unittest.main()
