import ctypes
import os
import subprocess
import sys
import traceback
import winreg
from core.logger.logger import logger


def is_venv_activated():
    return (sys.prefix != sys.base_prefix) or ("VIRTUAL_ENV" in os.environ)


def is_registry_already_setup():
    try:
        key_path = r"Software\Classes\jarvis\shell\open\command"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, "")
            return bool(value)
    except Exception:
        return False


def get_native_launcher_path(current_dir):
    return os.path.join(current_dir, "Data", "bin", "jarvis.exe")


def get_launcher_source_path(current_dir):
    return os.path.join(current_dir, "launcher", "JarvisLauncher.cs")


def get_icon_paths(current_dir):
    icons_dir = os.path.join(current_dir, "Data", "icons")
    return os.path.join(icons_dir, "jarvis.png"), os.path.join(icons_dir, "jarvis.ico")


def ensure_jarvis_ico(current_dir):
    png_path, ico_path = get_icon_paths(current_dir)
    if os.path.exists(ico_path):
        if not os.path.exists(png_path) or os.path.getmtime(ico_path) >= os.path.getmtime(png_path):
            return ico_path

    if not os.path.exists(png_path):
        return ico_path if os.path.exists(ico_path) else None

    try:
        from PIL import Image

        with Image.open(png_path) as src_img:
            rgba = src_img.convert("RGBA")
            size = max(rgba.size)
            canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            canvas.paste(rgba, ((size - rgba.width) // 2, (size - rgba.height) // 2), rgba)
            os.makedirs(os.path.dirname(ico_path), exist_ok=True)
            canvas.save(
                ico_path,
                format="ICO",
                sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
            )
        if os.path.exists(ico_path):
            return ico_path
    except Exception as e:
        logger.warning(f"Could not generate jarvis.ico from jarvis.png: {e}")

    return ico_path if os.path.exists(ico_path) else None


def find_csc_compiler():
    sys_root = os.environ.get("SystemRoot", r"C:\Windows")
    candidates = [
        os.path.join(sys_root, "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe"),
        os.path.join(sys_root, "Microsoft.NET", "Framework", "v4.0.30319", "csc.exe"),
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def is_native_launcher_fresh(current_dir):
    exe_path = get_native_launcher_path(current_dir)
    src_path = get_launcher_source_path(current_dir)
    if not os.path.exists(exe_path) or not os.path.exists(src_path):
        return False
    exe_mtime = os.path.getmtime(exe_path)
    if exe_mtime < os.path.getmtime(src_path):
        return False
    _, ico_path = get_icon_paths(current_dir)
    if os.path.exists(ico_path) and exe_mtime < os.path.getmtime(ico_path):
        return False
    return True


def cleanup_stale_launcher_binaries(current_dir):
    bin_dir = os.path.dirname(get_native_launcher_path(current_dir))
    if not os.path.isdir(bin_dir):
        return
    try:
        for name in os.listdir(bin_dir):
            if name.lower().startswith("jarvis.exe.old"):
                try:
                    os.remove(os.path.join(bin_dir, name))
                except Exception:
                    pass
    except Exception:
        pass


def build_native_launcher(current_dir):
    cleanup_stale_launcher_binaries(current_dir)
    src_path = get_launcher_source_path(current_dir)
    if not os.path.exists(src_path):
        logger.warning(f"Launcher source not found at {src_path}.")
        return False

    ico_path = ensure_jarvis_ico(current_dir)
    if is_native_launcher_fresh(current_dir):
        logger.info("Native 'jarvis.exe' launcher is already up to date.")
        return True

    csc_path = find_csc_compiler()
    if not csc_path:
        logger.warning(".NET Framework csc.exe compiler not found. Falling back to pip CLI stub.")
        return False

    target_exe = get_native_launcher_path(current_dir)
    os.makedirs(os.path.dirname(target_exe), exist_ok=True)
    temp_exe = target_exe + ".new"

    if os.path.exists(temp_exe):
        try:
            os.remove(temp_exe)
        except Exception:
            pass

    cmd = [
        csc_path,
        "/nologo",
        "/optimize+",
        "/target:exe",
        "/platform:anycpu",
        f"/out:{temp_exe}",
    ]
    if ico_path and os.path.exists(ico_path):
        cmd.append(f"/win32icon:{ico_path}")
    cmd.append(src_path)

    try:
        logger.info("Compiling native 'jarvis.exe' launcher with embedded icon...")
        result = subprocess.run(cmd, cwd=current_dir, capture_output=True, text=True, check=False)
        if result.returncode != 0 or not os.path.exists(temp_exe):
            err_msg = (result.stderr or result.stdout or "").strip()
            logger.warning(f"Native launcher build failed: {err_msg}")
            if os.path.exists(temp_exe):
                try:
                    os.remove(temp_exe)
                except Exception:
                    pass
            return False

        try:
            os.replace(temp_exe, target_exe)
        except PermissionError:
            swapped = False
            for old_candidate in (target_exe + ".old", f"{target_exe}.old.{os.getpid()}"):
                try:
                    if os.path.exists(old_candidate):
                        os.remove(old_candidate)
                except Exception:
                    continue
                try:
                    os.replace(target_exe, old_candidate)
                    os.replace(temp_exe, target_exe)
                    swapped = True
                    break
                except Exception:
                    continue
            if not swapped:
                logger.warning("Could not replace Data\\bin\\jarvis.exe because Jarvis is currently running. Close Jarvis and re-run SetupRegistry.py.")
                try:
                    os.remove(temp_exe)
                except Exception:
                    pass
                return os.path.exists(target_exe)

        logger.info(f"SUCCESS: Built native launcher -> {target_exe}")
        return True
    except Exception as e:
        logger.warning(f"Unexpected error building native launcher: {e}")
        if os.path.exists(temp_exe):
            try:
                os.remove(temp_exe)
            except Exception:
                pass
        return False


def remove_legacy_pip_stub(current_dir):
    legacy_exe = os.path.join(current_dir, ".venv", "Scripts", "jarvis.exe")
    try:
        subprocess.run(
            [sys.executable, "-m", "pip", "uninstall", "-y", "jarvis-cli"],
            cwd=current_dir,
            capture_output=True,
            text=True,
            check=False,
        )
    except Exception:
        pass

    if os.path.exists(legacy_exe):
        try:
            os.remove(legacy_exe)
            logger.info("Removed legacy pip 'jarvis.exe' stub from .venv\\Scripts.")
        except Exception:
            pass


def is_cli_already_installed(current_dir):
    exe_path = os.path.join(current_dir, ".venv", "Scripts", "jarvis.exe")
    return os.path.exists(exe_path)


def create_setup_file(current_dir):
    setup_path = os.path.join(current_dir, "setup.py")
    if os.path.exists(setup_path):
        return True

    setup_content = """from setuptools import setup, find_packages

setup(
    name="jarvis-cli",
    version="3.0.0",
    packages=find_packages(),
    py_modules=["main"],
    entry_points={
        "console_scripts": [
            "jarvis=main:main",
        ],
    },
)
"""
    try:
        with open(setup_path, "w", encoding="utf-8") as f:
            f.write(setup_content)
        logger.info("SUCCESS: Automatically generated 'setup.py'.")
        return True
    except Exception as e:
        logger.error(f"ERROR: Failed to create 'setup.py': {e}")
        return False


def register_custom_protocol(current_dir):
    protocol_name = "jarvis"
    handler_script = os.path.join(current_dir, "JarvisProtocol.py")

    if not os.path.exists(handler_script):
        logger.warning(f"'JarvisProtocol.py' not found at {handler_script}.")

    python_exe = sys.executable
    command = f'conhost.exe "{python_exe}" "{handler_script}" "%1"'

    try:
        key_path = fr"Software\Classes\{protocol_name}"
        winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path)

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_WRITE) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, f"URL:{protocol_name.capitalize()} Protocol")
            winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")

        command_key_path = fr"{key_path}\shell\open\command"
        winreg.CreateKey(winreg.HKEY_CURRENT_USER, command_key_path)

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, command_key_path, 0, winreg.KEY_WRITE) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)

        logger.info("SUCCESS: URL Protocol 'jarvis://' registered.")
        return True
    except PermissionError:
        logger.error("Permission denied while writing to Windows Registry. Run as Administrator.")
        return False
    except Exception as e:
        logger.error(f"Failed to register URL protocol: {e}")
        return False


def install_cli_package(current_dir):
    setup_file = os.path.join(current_dir, "setup.py")
    if not os.path.exists(setup_file):
        logger.error("'setup.py' missing. Cannot build CLI command.")
        return False

    try:
        logger.info("Building 'jarvis' CLI command inside virtual environment...")
        python_exe = sys.executable
        result = subprocess.run(
            [python_exe, "-m", "pip", "install", "-e", "."],
            cwd=current_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            logger.info("SUCCESS: 'jarvis' CLI command installed.")
            return True
        else:
            logger.error(f"pip install failed:\n{result.stderr.strip()}")
            return False
    except FileNotFoundError:
        logger.error("Python executable or pip module not found.")
        return False
    except Exception as e:
        logger.error(f"Unexpected error during CLI installation: {e}")
        return False


def broadcast_env_change():
    try:
        HWND_BROADCAST = 0xFFFF
        WM_SETTINGCHANGE = 0x001A
        SMTO_ABORTIFHUNG = 0x0002
        ctypes.windll.user32.SendMessageTimeoutW(
            HWND_BROADCAST,
            WM_SETTINGCHANGE,
            0,
            "Environment",
            SMTO_ABORTIFHUNG,
            5000,
            ctypes.byref(ctypes.c_size_t()),
        )
    except Exception:
        pass


def ensure_user_path(current_dir, preferred_bin_dir, before_dir=None):
    if not os.path.exists(preferred_bin_dir):
        logger.warning(f"Directory not found for PATH: {preferred_bin_dir}")
        return False

    try:
        key_path = r"Environment"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                current_path, reg_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                current_path = ""
                reg_type = winreg.REG_EXPAND_SZ

            raw_entries = [p.strip() for p in current_path.split(";") if p.strip()]
            deduped = []
            seen = set()
            for entry in raw_entries:
                norm = os.path.normcase(os.path.normpath(entry))
                if norm not in seen:
                    seen.add(norm)
                    deduped.append(entry)

            target_norm = os.path.normcase(os.path.normpath(preferred_bin_dir))
            before_norm = os.path.normcase(os.path.normpath(before_dir)) if before_dir else None

            filtered = [p for p in deduped if os.path.normcase(os.path.normpath(p)) != target_norm]

            insert_idx = len(filtered)
            if before_norm:
                for idx, entry in enumerate(filtered):
                    if os.path.normcase(os.path.normpath(entry)) == before_norm:
                        insert_idx = idx
                        break

            filtered.insert(insert_idx, preferred_bin_dir)
            new_path = ";".join(filtered)

            if new_path != current_path:
                winreg.SetValueEx(key, "Path", 0, reg_type, new_path)
                broadcast_env_change()
                logger.info(f"SUCCESS: Updated Windows PATH -> {preferred_bin_dir}")
            else:
                logger.info(f"PATH already configured -> {preferred_bin_dir}")
            return True
    except PermissionError:
        logger.error("Permission denied while updating environment variables.")
        return False
    except Exception as e:
        logger.error(f"Failed to update Windows PATH: {e}")
        return False


def register_app_paths(current_dir, exe_path):
    if not exe_path or not os.path.exists(exe_path):
        return False
    try:
        key_path = r"Software\Microsoft\Windows\CurrentVersion\App Paths\jarvis.exe"
        winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_WRITE) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, exe_path)
            winreg.SetValueEx(key, "Path", 0, winreg.REG_SZ, current_dir)
        logger.info(f"SUCCESS: Registered App Paths -> {exe_path}")
        return True
    except Exception as e:
        logger.warning(f"Could not register App Paths for jarvis.exe: {e}")
        return False


def create_start_menu_shortcut(current_dir, exe_path, use_embedded_icon=True):
    if not exe_path or not os.path.exists(exe_path):
        return False
    appdata = os.environ.get("APPDATA", "")
    if not appdata:
        return False
    programs_dir = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs")
    if not os.path.isdir(programs_dir):
        try:
            os.makedirs(programs_dir, exist_ok=True)
        except Exception:
            return False

    lnk_path = os.path.join(programs_dir, "Jarvis.lnk")
    _, ico_path = get_icon_paths(current_dir)
    if use_embedded_icon:
        icon_loc = f"{exe_path},0"
    elif os.path.exists(ico_path):
        icon_loc = f"{ico_path},0"
    else:
        icon_loc = f"{exe_path},0"

    sys_root = os.environ.get("SystemRoot", r"C:\Windows")
    ps_exe = os.path.join(sys_root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if not os.path.exists(ps_exe):
        ps_exe = "powershell.exe"

    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "$sc = $ws.CreateShortcut($env:JARVIS_LNK_PATH); "
        "$sc.TargetPath = $env:JARVIS_LNK_TARGET; "
        "$sc.WorkingDirectory = $env:JARVIS_LNK_WORKDIR; "
        "$sc.IconLocation = $env:JARVIS_LNK_ICON; "
        "$sc.Description = 'J.A.R.V.I.S. OS Agent'; "
        "$sc.Save()"
    )

    child_env = os.environ.copy()
    child_env["JARVIS_LNK_PATH"] = lnk_path
    child_env["JARVIS_LNK_TARGET"] = exe_path
    child_env["JARVIS_LNK_WORKDIR"] = current_dir
    child_env["JARVIS_LNK_ICON"] = icon_loc

    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            [ps_exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            env=child_env,
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=creationflags,
            check=False,
        )
        if res.returncode == 0 and os.path.exists(lnk_path):
            logger.info(f"SUCCESS: Start Menu shortcut configured -> {lnk_path}")
            return True
    except Exception as e:
        logger.warning(f"Could not create Start Menu shortcut: {e}")
    return False


def main():
    non_interactive = "--non-interactive" in [a.lower() for a in sys.argv[1:]] or not sys.stdin.isatty()
    logger.info("Initializing Smart Jarvis Setup System...")
    logger.info("=" * 50)

    try:
        root_dir = os.path.dirname(os.path.abspath(__file__))
        in_venv = is_venv_activated()
        reg_setup = is_registry_already_setup()

        if not in_venv:
            logger.warning("Virtual Environment (.venv) is NOT activated.")
            if reg_setup:
                logger.info("URL Protocol ('jarvis://') is ALREADY configured in Windows Registry.")
                logger.info("ACTION REQUIRED: To configure the CMD 'jarvis' command, activate '.venv' and run this script again.")
            else:
                logger.info("Setting up URL Protocol ('jarvis://') only...")
                register_custom_protocol(root_dir)
                logger.info("ACTION REQUIRED: To configure the CMD 'jarvis' command, activate '.venv' and run this script again.")
            logger.info("=" * 50)
            return

        logger.info("Active Virtual Environment detected. Verifying components...")

        if not reg_setup:
            register_custom_protocol(root_dir)
        else:
            logger.info("URL Protocol ('jarvis://') is already configured.")

        venv_scripts_path = os.path.join(root_dir, ".venv", "Scripts")
        native_ok = build_native_launcher(root_dir)

        if native_ok:
            native_exe = get_native_launcher_path(root_dir)
            native_bin_dir = os.path.dirname(native_exe)
            remove_legacy_pip_stub(root_dir)
            ensure_user_path(root_dir, native_bin_dir, before_dir=venv_scripts_path)
            register_app_paths(root_dir, native_exe)
            create_start_menu_shortcut(root_dir, native_exe, use_embedded_icon=True)
        else:
            if not is_cli_already_installed(root_dir):
                if create_setup_file(root_dir):
                    install_cli_package(root_dir)
            else:
                logger.info("'jarvis' CLI command is already installed.")
            ensure_user_path(root_dir, venv_scripts_path)
            fallback_exe = os.path.join(venv_scripts_path, "jarvis.exe")
            register_app_paths(root_dir, fallback_exe)
            create_start_menu_shortcut(root_dir, fallback_exe, use_embedded_icon=False)

        logger.info("=" * 50)
        logger.info("SETUP COMPLETED! Open a NEW Terminal window and type: jarvis")

    except Exception:
        logger.error("CRITICAL UNHANDLED ERROR:")
        traceback.print_exc()
    finally:
        if not non_interactive:
            try:
                input("\nPress Enter to exit...")
            except (EOFError, KeyboardInterrupt):
                pass


if __name__ == "__main__":
    main()
