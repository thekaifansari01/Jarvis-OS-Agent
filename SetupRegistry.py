import os
import sys
import winreg
import ctypes
import subprocess
import traceback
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

def is_cli_already_installed(current_dir):
    exe_path = os.path.join(current_dir, ".venv", "Scripts", "jarvis.exe")
    return os.path.exists(exe_path)

def is_path_already_added(current_dir):
    venv_scripts_path = os.path.join(current_dir, ".venv", "Scripts")
    try:
        key_path = r"Environment"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            current_path, _ = winreg.QueryValueEx(key, "Path")
            paths = [os.path.normcase(os.path.normpath(p.strip())) for p in current_path.split(";") if p.strip()]
            target_norm = os.path.normcase(os.path.normpath(venv_scripts_path))
            return target_norm in paths
    except Exception:
        return False

def create_setup_file(current_dir):
    setup_path = os.path.join(current_dir, "setup.py")
    if os.path.exists(setup_path):
        return True

    setup_content = """from setuptools import setup, find_packages

setup(
    name="jarvis-cli",
    version="2.0.0",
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
            check=False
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

def add_venv_to_system_path(current_dir):
    venv_scripts_path = os.path.join(current_dir, ".venv", "Scripts")

    if not os.path.exists(venv_scripts_path):
        logger.warning(f"Virtual environment folder not found at: {venv_scripts_path}")
        return False

    try:
        key_path = r"Environment"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                current_path, _ = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                current_path = ""

            new_path = f"{current_path};{venv_scripts_path}" if current_path else venv_scripts_path
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, new_path)

            HWND_BROADCAST = 0xFFFF
            WM_SETTINGCHANGE = 0x001A
            SMTO_ABORTIFHUNG = 0x0002
            ctypes.windll.user32.SendMessageTimeoutW(
                HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment",
                SMTO_ABORTIFHUNG, 5000, ctypes.byref(ctypes.c_ulong())
            )
            logger.info(f"SUCCESS: Added to Windows PATH -> {venv_scripts_path}")
            return True

    except PermissionError:
        logger.error("Permission denied while updating environment variables.")
        return False
    except Exception as e:
        logger.error(f"Failed to update Windows PATH: {e}")
        return False

def main():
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

        cli_installed = is_cli_already_installed(root_dir)
        path_added = is_path_already_added(root_dir)

        if reg_setup and cli_installed and path_added:
            logger.info("URL Protocol ('jarvis://') is already configured.")
            logger.info("'jarvis' CLI command is already installed.")
            logger.info("'.venv\\Scripts' is already present in Windows PATH.")
            logger.info("=" * 50)
            logger.info("ALL COMPONENTS ARE ALREADY CONFIGURED! No changes needed.")
            return

        logger.info("Active Virtual Environment detected. Verifying components...")

        if not reg_setup:
            register_custom_protocol(root_dir)
        else:
            logger.info("URL Protocol ('jarvis://') is already configured.")

        if not cli_installed:
            if create_setup_file(root_dir):
                install_cli_package(root_dir)
        else:
            logger.info("'jarvis' CLI command is already installed.")

        if not path_added:
            add_venv_to_system_path(root_dir)
        else:
            logger.info("'.venv\\Scripts' is already present in Windows PATH.")

        logger.info("=" * 50)
        logger.info("SETUP COMPLETED! Open a NEW Terminal window and type: jarvis")

    except Exception:
        logger.error("CRITICAL UNHANDLED ERROR:")
        traceback.print_exc()
    finally:
        input("\nPress Enter to exit...")

if __name__ == "__main__":
    main()