"""Controlled environment repair for failed preflight checks.

One-click repair (``check=None``) only touches **required**, applicable checks
that failed and advertise a repair action; an explicit check repairs that one
check.  Actions are limited to the pinned managed catalog (managed yt-dlp /
ffmpeg install + activate, the pinned managed CJK font, or ``ensure_dirs`` for
the data directory).  Checks that share one repair action (for example
ffmpeg/ffprobe/libass/libx264) are grouped so the action executes once and its
outcome is fanned out to every check.  Hardware-only checks and paths overridden
through environment variables/config return manual guidance instead of
pretending to fix them.  After any action the status cache is invalidated and a
fresh (force-probed) status is returned alongside per-check results.
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from vidtrans.domain.errors import DownloadError, ValidationError
from vidtrans.runtime import catalog, installer, resolver
from vidtrans.runtime import status as runtime_status
from vidtrans.runtime.fonts import download_managed_font
from vidtrans.runtime.installer import activate_tool, install_tool
from vidtrans.runtime.resolver import Runner
from vidtrans.runtime.state import (
    InstalledVersion,
    ToolState,
    load_state,
    save_state,
)

if TYPE_CHECKING:
    import httpx

    from vidtrans.config import Settings

# Managed install targets accepted from repair metadata (``target`` field).
_TOOL_TARGETS = frozenset({"ffmpeg", "yt-dlp"})
# Which managed install target fixes each check name.
_TOOL_FOR_CHECK = {
    "ffmpeg": "ffmpeg",
    "ffprobe": "ffmpeg",
    "libass": "ffmpeg",
    "libx264": "ffmpeg",
    "videotoolbox": "ffmpeg",
    "yt_dlp": "yt-dlp",
}
# Which resolved executable must be un-overridden for a check to be repairable.
# ffprobe resolves independently from ffmpeg (a VIDTRANS_FFMPEG override must
# not block repairing ffprobe, and a broken VIDTRANS_FFPROBE override only
# blocks the ffprobe check).
_RESOLUTION_TOOL_FOR_CHECK = {
    "ffmpeg": "ffmpeg",
    "ffprobe": "ffprobe",
    "libass": "ffmpeg",
    "libx264": "ffmpeg",
    "videotoolbox": "ffmpeg",
    "yt_dlp": "yt-dlp",
}
_REPAIRED_MESSAGES = {
    "ffmpeg": "已安装并启用受管 ffmpeg {version}",
    "yt-dlp": "已安装并启用受管 yt-dlp {version}",
}


def _override_message(tool: str) -> str:
    """Return the manual-repair message when ``tool`` resolution is overridden."""

    if tool == "yt-dlp":
        return (
            "检测到 yt-dlp 路径通过环境变量或配置覆盖，自动修复不会生效；"
            "请移除覆盖或手动修复后重试。"
        )
    if tool == "ffprobe":
        return (
            "检测到 ffprobe 路径通过环境变量或配置覆盖，自动修复不会生效；"
            "请移除覆盖或手动修复后重试。"
        )
    return (
        "检测到 ffmpeg 路径通过环境变量或配置覆盖，自动修复不会生效；"
        "请移除覆盖或手动修复后重试。"
    )


def _infer_repair(check_name: str) -> dict[str, Any] | None:
    """Fallback repair metadata for status payloads that omit ``repair``."""

    if check_name in _TOOL_FOR_CHECK:
        tool = _TOOL_FOR_CHECK[check_name]
        return {
            "kind": "install_tool",
            "label": f"安装受管 {tool}",
            "target": tool,
            "hint": None,
        }
    if check_name == "font":
        return {
            "kind": "download_font",
            "label": f"下载并安装 {catalog.MANAGED_FONT.family} 字体",
            "target": catalog.MANAGED_FONT.family,
            "hint": None,
        }
    if check_name == "data_dir_writable":
        return {
            "kind": "ensure_dir",
            "label": "创建数据目录",
            "target": None,
            "hint": None,
        }
    if check_name == "disk":
        return {
            "kind": "manual",
            "label": "释放磁盘空间",
            "target": None,
            "hint": "可用磁盘空间不足，请手动清理磁盘后重试。",
        }
    if check_name == "memory":
        return {
            "kind": "manual",
            "label": "释放可用内存",
            "target": None,
            "hint": "可用内存不足，请关闭占用内存的程序后重试。",
        }
    return None


def _clone_tool_state(entry: ToolState | None) -> ToolState | None:
    """Return a deep copy of one tool's state entry (or ``None``)."""

    if entry is None:
        return None
    return ToolState(
        active=entry.active,
        previous=entry.previous,
        installed={
            version: InstalledVersion(
                item.version, item.installed_at, item.size_bytes
            )
            for version, item in entry.installed.items()
        },
    )


def _managed_install_valid(
    settings: Settings,
    tool: str,
    version: str,
    *,
    runner: Runner | None,
) -> bool:
    """Validate the managed install directory for ``tool``/``version``.

    Runs the same execution checks the installer uses during staging; a binary
    that exists but is corrupted returns ``False`` so it can be reinstalled.
    """

    try:
        install_dir = installer.tool_install_dir(settings, tool, version)
    except ValidationError:
        return False
    platform = catalog.platform_key()
    if tool == "yt-dlp":
        binary = install_dir / catalog.binary_name("yt-dlp", platform)
        if not binary.is_file():
            return False
        ok, _message = resolver.validate_installation(
            "yt-dlp", (str(binary),), runner=runner
        )
        return ok
    if tool == "ffmpeg":
        ffmpeg_bin = install_dir / catalog.binary_name("ffmpeg", platform)
        ffprobe_bin = install_dir / catalog.binary_name("ffprobe", platform)
        if not ffmpeg_bin.is_file() or not ffprobe_bin.is_file():
            return False
        ok, _message = resolver.validate_installation(
            "ffmpeg", (str(ffmpeg_bin),), runner=runner
        )
        if not ok:
            return False
        ok_probe, _message = resolver.validate_installation(
            "ffprobe", (str(ffprobe_bin),), runner=runner
        )
        return ok_probe
    return False


def _begin_reinstall(
    settings: Settings, tool: str, version: str
) -> tuple[Path | None, ToolState | None]:
    """Stage a corrupted managed version aside and snapshot its state entry.

    Runs under the installer state guard so no concurrent install observes a
    half-mutated state: the broken directory is renamed to a hidden backup,
    the version is removed from ``installed`` (with active/previous references
    cleared consistently) and the prior ``ToolState`` is returned for rollback.
    The subsequent ``install_tool`` call sees no existing files and performs a
    verified reinstall instead of the idempotent skip.
    """

    data_path = Path(settings.data_path)
    install_dir = installer.tool_install_dir(settings, tool, version)
    backup_dir: Path | None = None
    snapshot: ToolState | None = None
    with installer._state_guard(settings):
        state = load_state(data_path)
        entry = state.tools.get(tool)
        snapshot = _clone_tool_state(entry)
        if install_dir.exists():
            backup_dir = install_dir.with_name(
                f".{install_dir.name}.broken-backup-{uuid.uuid4().hex}"
            )
            os.replace(install_dir, backup_dir)
        if entry is not None:
            entry.installed.pop(version, None)
            if entry.active == version:
                entry.active = (
                    entry.previous if entry.previous in entry.installed else None
                )
                entry.previous = None
            elif entry.previous == version:
                entry.previous = None
            save_state(data_path, state)
    return backup_dir, snapshot


def _rollback_reinstall(
    settings: Settings,
    tool: str,
    version: str,
    backup_dir: Path | None,
    snapshot: ToolState | None,
    *,
    created_version: str | None = None,
) -> None:
    """Restore the pre-reinstall directory and tool state after a failure.

    Any partial/new install directory created by the failed attempt is removed,
    the hidden backup is moved back to its original path and the exact prior
    ``ToolState`` entry is restored under the installer state guard, so a
    failed repair never leaves the environment without its previous (even if
    corrupted) tool state.
    """

    data_path = Path(settings.data_path)
    install_dir = installer.tool_install_dir(settings, tool, version)
    with installer._state_guard(settings):
        if created_version is not None and created_version != version:
            created_dir = installer.tool_install_dir(settings, tool, created_version)
            if created_dir.is_dir():
                shutil.rmtree(created_dir, ignore_errors=True)
            elif created_dir.exists():
                created_dir.unlink(missing_ok=True)
        if install_dir.is_dir():
            shutil.rmtree(install_dir, ignore_errors=True)
        elif install_dir.exists():
            install_dir.unlink(missing_ok=True)
        if backup_dir is not None and backup_dir.exists():
            install_dir.parent.mkdir(parents=True, exist_ok=True)
            os.replace(backup_dir, install_dir)
        state = load_state(data_path)
        if snapshot is None:
            state.tools.pop(tool, None)
        else:
            restored = _clone_tool_state(snapshot)
            if restored is not None:
                state.tools[tool] = restored
        save_state(data_path, state)


def _finalize_tool_state(
    settings: Settings,
    tool: str,
    *,
    backup_dir: Path | None,
    runner: Runner | None,
) -> None:
    """Clean up a reinstall backup and remove stale active/previous references.

    A previous version that is no longer installed, equals the active version,
    or fails managed validation is cleared so rollback never points at a broken
    or missing version.  Validation runs before taking the state guard to keep
    the locked section short.
    """

    data_path = Path(settings.data_path)
    entry = load_state(data_path).tools.get(tool)
    invalid_previous: str | None = None
    if entry is not None and entry.previous is not None:
        previous = entry.previous
        if previous not in entry.installed or not _managed_install_valid(
            settings, tool, previous, runner=runner
        ):
            invalid_previous = previous
    with installer._state_guard(settings):
        if backup_dir is not None:
            if backup_dir.is_dir():
                shutil.rmtree(backup_dir, ignore_errors=True)
            elif backup_dir.exists():
                backup_dir.unlink(missing_ok=True)
        state = load_state(data_path)
        tool_state = state.tools.get(tool)
        changed = False
        if tool_state is not None:
            if (
                tool_state.active is not None
                and tool_state.active not in tool_state.installed
            ):
                tool_state.active = None
                changed = True
            if tool_state.previous is not None and (
                tool_state.previous not in tool_state.installed
                or tool_state.previous == tool_state.active
                or tool_state.previous == invalid_previous
            ):
                tool_state.previous = None
                changed = True
            if (
                tool_state.active is None
                and tool_state.previous is None
                and not tool_state.installed
            ):
                state.tools.pop(tool, None)
                changed = True
        if changed:
            save_state(data_path, state)


def _repair_tool(
    settings: Settings,
    tool: str,
    *,
    runner: Runner | None,
    client: httpx.Client | None,
) -> str:
    """Install (or transactionally reinstall a corrupted copy) and activate.

    A valid existing/latest install is activated directly.  When the latest
    installed version is corrupted it is staged aside with a state snapshot,
    reinstalled, and either finalized (backup removed, stale references
    cleared) or fully rolled back to the prior directory/state on failure.
    """

    version = install_tool(settings, tool, None, client=client, runner=runner)
    if _managed_install_valid(settings, tool, version, runner=runner):
        activate_tool(settings, tool, version)
        _finalize_tool_state(settings, tool, backup_dir=None, runner=runner)
        return version

    backup_dir, snapshot = _begin_reinstall(settings, tool, version)
    new_version: str | None = None
    try:
        new_version = install_tool(settings, tool, None, client=client, runner=runner)
        if not _managed_install_valid(settings, tool, new_version, runner=runner):
            raise DownloadError(f"受管 {tool} 校验失败")
        activate_tool(settings, tool, new_version)
    except BaseException:
        _rollback_reinstall(
            settings,
            tool,
            version,
            backup_dir,
            snapshot,
            created_version=new_version,
        )
        raise
    _finalize_tool_state(settings, tool, backup_dir=backup_dir, runner=runner)
    return new_version


def _select_action(
    check_row: dict[str, Any],
    settings: Settings,
    *,
    env: Mapping[str, str] | None,
) -> tuple[dict[str, str] | None, tuple[str, str | None] | None]:
    """Classify one selected check into a direct result or a repair action.

    Returns ``(direct_result, action)`` where ``action`` is
    ``(kind, target_tool)`` for executable repairs or ``None`` when a direct
    result (skipped/manual) was produced.
    """

    name = str(check_row.get("name") or "")
    if not check_row.get("applicable", True):
        return {
            "check": name,
            "status": "skipped",
            "message": "当前平台或硬件不适用，无需修复",
        }, None
    if check_row.get("ok"):
        return {
            "check": name,
            "status": "skipped",
            "message": "检查已通过，无需修复",
        }, None
    repair = check_row.get("repair")
    if not isinstance(repair, dict):
        repair = _infer_repair(name)
    if not isinstance(repair, dict):
        return {
            "check": name,
            "status": "manual",
            "message": "无法自动修复，请手动处理后重试。",
        }, None
    kind = str(repair.get("kind") or "manual")
    target = repair.get("target")
    hint = repair.get("hint")
    if kind == "manual":
        message = (
            str(hint) if hint else str(repair.get("label") or "请手动处理后重试。")
        )
        return {"check": name, "status": "manual", "message": message}, None
    if kind == "install_tool":
        tool = target if target in _TOOL_TARGETS else _TOOL_FOR_CHECK.get(name)
        if tool not in _TOOL_TARGETS:
            return {
                "check": name,
                "status": "manual",
                "message": "无法自动修复，请手动处理后重试。",
            }, None
        resolution_tool = _RESOLUTION_TOOL_FOR_CHECK.get(name, tool)
        if resolver.resolve_tool(resolution_tool, settings, env=env).source == "env":
            return {
                "check": name,
                "status": "manual",
                "message": _override_message(resolution_tool),
            }, None
        return None, ("install_tool", tool)
    if kind in {"download_font", "ensure_dir"}:
        return None, (kind, None)
    return {
        "check": name,
        "status": "manual",
        "message": str(hint)
        if hint
        else "无法自动修复，请手动处理后重试。",
    }, None


def _execute_action(
    kind: str,
    target: str | None,
    settings: Settings,
    *,
    runner: Runner | None,
    client: httpx.Client | None,
) -> tuple[str, str]:
    """Execute one grouped repair action and return ``(status, message)``."""

    if kind == "install_tool" and target in _TOOL_TARGETS:
        try:
            version = _repair_tool(settings, target, runner=runner, client=client)
        except Exception as exc:  # noqa: BLE001 - per-item failure must be reported
            return "failed", f"安装受管 {target} 失败: {exc}"
        return (
            "repaired",
            _REPAIRED_MESSAGES[target].format(version=version),
        )
    if kind == "download_font":
        try:
            download_managed_font(settings, client=client)
        except Exception as exc:  # noqa: BLE001 - per-item failure must be reported
            return (
                "failed",
                (
                    f"字体下载失败: {exc}；可手动安装 "
                    f"{catalog.MANAGED_FONT.family} 后重试。"
                ),
            )
        return (
            "repaired",
            f"已下载并注册受管字体 {catalog.MANAGED_FONT.family}",
        )
    if kind == "ensure_dir":
        try:
            settings.ensure_dirs()
        except Exception as exc:  # noqa: BLE001 - per-item failure must be reported
            return "failed", f"创建数据目录失败: {exc}"
        return "repaired", "已创建数据目录"
    return "manual", "无法自动修复，请手动处理后重试。"


def repair_environment(
    settings: Settings,
    check: str | None = None,
    *,
    runner: Runner | None = None,
    client: httpx.Client | None = None,
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
    **check_kwargs: Any,
) -> dict[str, Any]:
    """Repair failed environment checks and return per-item results + status.

    Args:
        settings: Application settings (data directory, tool overrides).
        check: Check name to repair, or ``None``/empty for one-click repair of
            required, applicable failed checks.
        runner: Injectable subprocess runner for install validation/probes.
        client: Injectable httpx client for catalog downloads (tests).
        env: Environment mapping forwarded to tool resolution (tests).
        platform: Optional platform override forwarded to status/checks.
        **check_kwargs: Extra keyword arguments forwarded to
            ``collect_checks`` (font dirs/disk/memory probes in tests).

    Returns:
        ``{"results": [{check, status, message}, ...], "status": EnvironmentStatus}``
        where checks sharing one repair action are fanned out from a single
        execution and ``status`` is a freshly force-probed payload (also stored
        in the status cache).

    Raises:
        ValidationError: If an explicit ``check`` name is not a known check.
        Exception: Any failure from the initial status collection propagates.
    """

    requested: str | None = (
        (check.strip() or None) if isinstance(check, str) else check
    )
    initial = runtime_status.build_environment_status(
        settings, runner=runner, env=env, platform=platform, **check_kwargs
    )
    checks = list(initial.get("checks", []))
    checks_by_name = {str(item.get("name")): item for item in checks}
    if requested is not None and requested not in checks_by_name:
        raise ValidationError(f"未知的环境检查项: {requested}")
    if requested is None:
        selected = [
            item
            for item in checks
            if item.get("required", True)
            and item.get("applicable", True)
            and not item.get("ok")
        ]
    else:
        selected = [checks_by_name[requested]]

    action_outcomes: dict[tuple[str, str | None], tuple[str, str]] = {}
    results: list[dict[str, str]] = []
    for check_row in selected:
        name = str(check_row.get("name") or "")
        direct, action = _select_action(check_row, settings, env=env)
        if direct is not None:
            results.append(direct)
            continue
        if action is None:
            continue
        if action not in action_outcomes:
            action_outcomes[action] = _execute_action(
                action[0],
                action[1],
                settings,
                runner=runner,
                client=client,
            )
        outcome_status, outcome_message = action_outcomes[action]
        results.append(
            {"check": name, "status": outcome_status, "message": outcome_message}
        )

    runtime_status.invalidate_status_cache()
    final_status = runtime_status.get_environment_status(
        settings,
        force=True,
        runner=runner,
        env=env,
        platform=platform,
        **check_kwargs,
    )
    final_checks = {
        str(item.get("name")): item for item in final_status.get("checks", [])
    }
    reconciled: list[dict[str, str]] = []
    for result in results:
        if result["status"] == "repaired":
            final_check = final_checks.get(result["check"])
            if final_check is None or not final_check.get("ok"):
                detail = ""
                if final_check is not None:
                    detail = str(final_check.get("detail") or "")
                message = "修复后检查仍未通过" + (f": {detail}" if detail else "")
                result = {
                    "check": result["check"],
                    "status": "failed",
                    "message": message,
                }
        reconciled.append(result)
    return {"results": reconciled, "status": final_status}
