"""Intégration Windows pour LeadRadar : icône .ico, fenêtre app dédiée, raccourci Bureau et tâche nocturne."""
from __future__ import annotations

import logging
import math
import os
import shutil
import struct
import subprocess
import sys
import webbrowser
from pathlib import Path

from . import APP_NAME
from .config import APP_DIR, DATA_DIR, WEB_DIR

log = logging.getLogger("leadradar.desktop")

ICON_PATH = WEB_DIR / "icon.ico"
APP_BROWSER_PROFILE = DATA_DIR / "app-window"
NIGHT_TASK_NAME = "LeadRadar (Routine Nocturne)"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def make_radar_icon(path: Path = ICON_PATH, sizes=(16, 24, 32, 48, 64, 128, 256)) -> Path:
    """Génère une icône .ico moderne (carré arrondi bleu-cyan → indigo + anneaux radar + cible)."""

    def render(size: int) -> bytes:
        ss = 3 if size > 64 else 4
        rows = []
        for py in range(size):
            row = bytearray()
            for px in range(size):
                acc = [0.0, 0.0, 0.0, 0.0]
                for sy in range(ss):
                    for sx in range(ss):
                        x = (px + (sx + 0.5) / ss) / size * 2 - 1
                        y = (py + (sy + 0.5) / ss) / size * 2 - 1
                        qx, qy = max(abs(x) - 0.56, 0.0), max(abs(y) - 0.56, 0.0)
                        if abs(x) > 0.96 or abs(y) > 0.96 or qx * qx + qy * qy > 0.40 ** 2:
                            continue
                        t = (x - y + 2.0) / 4.0
                        # Dégradé cyan (#0ea5e9) -> indigo (#4f46e5)
                        r_c = 14 + (79 - 14) * t
                        g_c = 165 + (70 - 165) * t
                        b_c = 233 + (229 - 233) * t

                        dist = math.hypot(x, y)
                        # Faisceau diagonal haut-droite
                        ang = math.atan2(-y, x)  # +y vers le bas -> -y vers le haut
                        beam = abs(ang - math.pi / 4) < 0.09 and dist <= 0.72
                        # Anneaux concentriques + point central + cible émeraude
                        ring1 = abs(dist - 0.66) < 0.055
                        ring2 = abs(dist - 0.36) < 0.05
                        center = dist < 0.12
                        blip = math.hypot(x - 0.35, y + 0.35) < 0.13

                        if blip:
                            r_c, g_c, b_c = 52.0, 211.0, 153.0
                        elif center or beam:
                            r_c, g_c, b_c = 255.0, 255.0, 255.0
                        elif ring1 or ring2:
                            # Blanc semi-transparent mélangé au fond
                            alpha = 0.72 if ring2 else 0.45
                            r_c = r_c * (1 - alpha) + 255.0 * alpha
                            g_c = g_c * (1 - alpha) + 255.0 * alpha
                            b_c = b_c * (1 - alpha) + 255.0 * alpha

                        acc[0] += r_c
                        acc[1] += g_c
                        acc[2] += b_c
                        acc[3] += 255.0
                n = ss * ss
                row += bytes((int(acc[2] / n), int(acc[1] / n), int(acc[0] / n), int(acc[3] / n)))
            rows.append(bytes(row))
        pixels = b"".join(reversed(rows))
        mask = bytes(((size + 31) // 32 * 4) * size)
        header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(pixels) + len(mask), 0, 0, 0, 0)
        return header + pixels + mask

    images = [render(s) for s in sizes]
    offset = 6 + 16 * len(images)
    out = bytearray(struct.pack("<HHH", 0, 1, len(images)))
    for s, img in zip(sizes, images):
        out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(img), offset)
        offset += len(img)
    for img in images:
        out += img
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(out))
    return path


def find_app_browser(pref: str = "chrome") -> str | None:
    candidates = {
        "chrome": [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        ],
        "edge": [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ],
        "brave": [
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"),
        ],
    }
    order = [pref] + [k for k in ("chrome", "edge", "brave") if k != pref]
    for key in order:
        for p in candidates.get(key, []):
            if p and Path(p).is_file():
                return p
        exe = shutil.which(key)
        if exe:
            return exe
    return None


def _normal_startupinfo():
    if os.name != "nt":
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 1  # SW_SHOWNORMAL : ne jamais hériter de SW_HIDE d'un parent en arrière-plan
    return si


def focus_existing_window(title_substr: str = APP_NAME) -> bool:
    """Si une fenêtre visible LeadRadar est déjà ouverte, la restaure et la ramène au premier plan."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum_cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            cls_buf = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls_buf, 64)
            if cls_buf.value != "Chrome_WidgetWin_1":
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if title_substr.lower() in buf.value.lower():
                    found.append(hwnd)
                    return False
            return True

        user32.EnumWindows(enum_cb, 0)
        if found:
            hwnd = found[0]
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return True
    except (ImportError, AttributeError, OSError):
        pass
    return False


def open_app_window(url: str, *, mode: str = "app", browser: str = "chrome") -> None:
    """Ouvre LeadRadar dans une fenêtre d'application dédiée visible (sans onglets ni barre d'adresse)."""
    if focus_existing_window(APP_NAME):
        return
    if mode == "app":
        exe = find_app_browser(browser)
        if exe:
            APP_BROWSER_PROFILE.mkdir(parents=True, exist_ok=True)
            args = [
                exe,
                f"--app={url}",
                "--window-size=1380,900",
                f"--user-data-dir={APP_BROWSER_PROFILE}",
                "--no-first-run",
                "--no-default-browser-check",
            ]
            try:
                subprocess.Popen(
                    args,
                    close_fds=True,
                    startupinfo=_normal_startupinfo(),
                    creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                )
                return
            except OSError as e:
                log.warning("Ouverture en mode application impossible : %s", e)
    webbrowser.open(url)


def open_external_url(url: str, browser: str = "chrome") -> None:
    """Ouvre un lien externe dans le navigateur principal (sessions déjà connectées)."""
    exe = find_app_browser(browser)
    if exe:
        try:
            subprocess.Popen(
                [exe, url],
                close_fds=True,
                startupinfo=_normal_startupinfo(),
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
            return
        except OSError:
            pass
    webbrowser.open(url)


def desktop_dir() -> Path:
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0:
            return Path(buf.value)
    except (ImportError, AttributeError, OSError):
        pass
    return Path.home() / "Desktop"


def start_menu_dir() -> Path:
    return Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def pythonw_exe() -> Path:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return w if w.exists() else exe


def _ps_quote(s: object) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def _powershell(script: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW,
    )


def create_shortcut(lnk_path: Path, arguments: str, description: str) -> Path:
    if not ICON_PATH.exists():
        make_radar_icon(ICON_PATH)
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    script = "\n".join([
        "$s = New-Object -ComObject WScript.Shell",
        f"$l = $s.CreateShortcut({_ps_quote(lnk_path)})",
        f"$l.TargetPath = {_ps_quote(pythonw_exe())}",
        f"$l.Arguments = {_ps_quote(arguments)}",
        f"$l.WorkingDirectory = {_ps_quote(APP_DIR)}",
        f"$l.IconLocation = {_ps_quote(str(ICON_PATH) + ',0')}",
        f"$l.Description = {_ps_quote(description)}",
        "$l.Save()",
    ])
    res = _powershell(script)
    if res.returncode != 0:
        raise OSError((res.stderr or res.stdout or "Impossible de créer le raccourci").strip())
    return lnk_path


def register_night_task(night_time: str = "03:30") -> tuple[bool, str]:
    """Crée ou met à jour la tâche planifiée Windows pour la routine nocturne (collecte + analyse IA + Top 10 brouillons)."""
    hh_mm = night_time.strip()
    if len(hh_mm) != 5 or ":" not in hh_mm:
        hh_mm = "03:30"
    args = f'"{APP_DIR / "leadradar.py"}" --nightly'
    script = "\n".join([
        "$ErrorActionPreference = 'Stop'",
        f"$trigger = New-ScheduledTaskTrigger -Daily -At {hh_mm}",
        f"$action = New-ScheduledTaskAction -Execute {_ps_quote(pythonw_exe())} -Argument {_ps_quote(args)} -WorkingDirectory {_ps_quote(APP_DIR)}",
        "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew",
        "$principal = New-ScheduledTaskPrincipal -UserId \"$env:USERDOMAIN\\$env:USERNAME\" -LogonType Interactive -RunLevel Limited",
        f"Register-ScheduledTask -TaskName {_ps_quote(NIGHT_TASK_NAME)} -Trigger $trigger -Action $action -Settings $settings -Principal $principal -Description 'LeadRadar : collecte nocturne + qualification IA + brouillons du matin' -Force | Out-Null",
    ])
    res = _powershell(script)
    if res.returncode != 0:
        return False, (res.stderr or res.stdout or "Erreur création tâche planifiée").strip()
    return True, f"Tâche Windows « {NIGHT_TASK_NAME} » planifiée chaque jour à {hh_mm}"


def unregister_night_task() -> bool:
    script = f"Unregister-ScheduledTask -TaskName {_ps_quote(NIGHT_TASK_NAME)} -Confirm:$false -ErrorAction SilentlyContinue"
    res = _powershell(script)
    return res.returncode == 0


def install_desktop_integration(night_time: str = "03:30", with_night_task: bool = True) -> dict:
    """Crée l'icône, le raccourci Bureau, le raccourci Menu Démarrer et la tâche nocturne Windows."""
    make_radar_icon(ICON_PATH)
    entry = str(APP_DIR / "leadradar.py")
    desktop_lnk = create_shortcut(
        desktop_dir() / f"{APP_NAME}.lnk",
        f'"{entry}"',
        "LeadRadar — Radar d'opportunités clients (fenêtre dédiée)",
    )
    start_lnk = create_shortcut(
        start_menu_dir() / APP_NAME / f"{APP_NAME}.lnk",
        f'"{entry}"',
        "LeadRadar — Radar d'opportunités clients",
    )
    task_ok, task_msg = (False, "Désactivée")
    if with_night_task:
        task_ok, task_msg = register_night_task(night_time)
    return {
        "icon": str(ICON_PATH),
        "desktop_shortcut": str(desktop_lnk),
        "start_menu_shortcut": str(start_lnk),
        "night_task_ok": task_ok,
        "night_task_msg": task_msg,
    }


def uninstall_desktop_integration() -> dict:
    removed = []
    for p in (desktop_dir() / f"{APP_NAME}.lnk", start_menu_dir() / APP_NAME / f"{APP_NAME}.lnk"):
        if p.exists():
            p.unlink(missing_ok=True)
            removed.append(str(p))
    sm_folder = start_menu_dir() / APP_NAME
    if sm_folder.exists() and not any(sm_folder.iterdir()):
        sm_folder.rmdir()
    task_removed = unregister_night_task()
    return {"removed": removed, "night_task_removed": task_removed}
