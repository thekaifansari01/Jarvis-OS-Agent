using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;

[assembly: AssemblyTitle("Jarvis")]
[assembly: AssemblyDescription("J.A.R.V.I.S. OS Agent Launcher")]
[assembly: AssemblyProduct("J.A.R.V.I.S. OS Agent")]
[assembly: AssemblyVersion("2.0.0.0")]
[assembly: AssemblyFileVersion("2.0.0.0")]

namespace JarvisLauncher
{
    internal static class Program
    {
        private const uint EVENT_MODIFY_STATE = 0x0002;
        private const uint SYNCHRONIZE = 0x00100000;
        private const uint ASFW_ANY = 0xFFFFFFFF;
        private const int SW_HIDE = 0;
        private const uint CTRL_C_EVENT = 0;
        private const uint CTRL_BREAK_EVENT = 1;
        private const uint CTRL_CLOSE_EVENT = 2;
        private const uint CTRL_LOGOFF_EVENT = 5;
        private const uint CTRL_SHUTDOWN_EVENT = 6;

        private delegate bool ConsoleCtrlDelegate(uint ctrlType);

        [DllImport("kernel32.dll", EntryPoint = "OpenEventW", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr OpenEvent(uint dwDesiredAccess, bool bInheritHandle, string lpName);

        [DllImport("kernel32.dll", EntryPoint = "OpenMutexW", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr OpenMutex(uint dwDesiredAccess, bool bInheritHandle, string lpName);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetEvent(IntPtr hEvent);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr hObject);

        [DllImport("kernel32.dll")]
        private static extern IntPtr GetConsoleWindow();

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern uint GetConsoleProcessList(uint[] lpdwProcessList, uint dwProcessCount);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetConsoleCtrlHandler(ConsoleCtrlDelegate handlerRoutine, bool add);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool AllowSetForegroundWindow(uint dwProcessId);

        [DllImport("user32.dll")]
        private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        [DllImport("user32.dll")]
        private static extern bool IsWindowVisible(IntPtr hWnd);

        private static readonly object ChildLock = new object();
        private static Process _childProc = null;
        private static volatile bool _closingRequested = false;
        private static ConsoleCtrlDelegate _ctrlHandlerRef = null;

        private static string QuoteArg(string arg)
        {
            if (string.IsNullOrEmpty(arg))
            {
                return "\"\"";
            }

            bool needsQuotes = false;
            for (int i = 0; i < arg.Length; i++)
            {
                char c = arg[i];
                if (c == ' ' || c == '\t' || c == '"')
                {
                    needsQuotes = true;
                    break;
                }
            }

            if (!needsQuotes)
            {
                return arg;
            }

            StringBuilder sb = new StringBuilder();
            sb.Append('"');
            int backslashes = 0;
            for (int i = 0; i < arg.Length; i++)
            {
                char c = arg[i];
                if (c == '\\')
                {
                    backslashes++;
                }
                else if (c == '"')
                {
                    sb.Append('\\', backslashes * 2 + 1);
                    sb.Append('"');
                    backslashes = 0;
                }
                else
                {
                    if (backslashes > 0)
                    {
                        sb.Append('\\', backslashes);
                        backslashes = 0;
                    }
                    sb.Append(c);
                }
            }

            if (backslashes > 0)
            {
                sb.Append('\\', backslashes * 2);
            }
            sb.Append('"');
            return sb.ToString();
        }

        private static bool IsRuntimeLaunch(string[] args)
        {
            if (args == null || args.Length == 0)
            {
                return true;
            }

            for (int i = 0; i < args.Length; i++)
            {
                string raw = args[i];
                if (raw == null)
                {
                    continue;
                }
                string a = raw.Trim().ToLowerInvariant();
                if (a.Length == 0)
                {
                    continue;
                }
                if (a == "test_jarvis" || a == "no_wake" || a == "--debug" || a == "debug" ||
                    a == "--verbose" || a == "-v" || a == "--tray" || a.StartsWith("voice="))
                {
                    continue;
                }
                return false;
            }

            return true;
        }

        private static bool HasTrayFlag(string[] args)
        {
            if (args == null || args.Length == 0)
            {
                return false;
            }

            for (int i = 0; i < args.Length; i++)
            {
                string raw = args[i];
                if (raw != null && raw.Trim().ToLowerInvariant() == "--tray")
                {
                    return true;
                }
            }

            return false;
        }

        private static string ComputePathHash(string repoRoot)
        {
            string normalized = Path.GetFullPath(repoRoot).Replace('/', '\\').TrimEnd('\\').ToLowerInvariant();
            using (SHA256 sha = SHA256.Create())
            {
                byte[] bytes = Encoding.UTF8.GetBytes(normalized);
                byte[] digest = sha.ComputeHash(bytes);
                StringBuilder sb = new StringBuilder(16);
                for (int i = 0; i < 8; i++)
                {
                    sb.Append(digest[i].ToString("x2"));
                }
                return sb.ToString();
            }
        }

        private static bool TryWakeRunningInstance(string repoRoot, bool silentOnly)
        {
            string hash = ComputePathHash(repoRoot);
            string wakeName = "Local\\JarvisOSAgent_Wake_" + hash;
            string mutexName = "Local\\JarvisOSAgent_Mutex_" + hash;

            IntPtr hEvent = OpenEvent(EVENT_MODIFY_STATE, false, wakeName);
            if (hEvent != IntPtr.Zero)
            {
                try
                {
                    if (!silentOnly)
                    {
                        AllowSetForegroundWindow(ASFW_ANY);
                        SetEvent(hEvent);
                    }
                }
                finally
                {
                    CloseHandle(hEvent);
                }
                return true;
            }

            IntPtr hMutex = OpenMutex(SYNCHRONIZE, false, mutexName);
            if (hMutex != IntPtr.Zero)
            {
                CloseHandle(hMutex);
                if (silentOnly)
                {
                    return true;
                }

                for (int i = 0; i < 12; i++)
                {
                    Thread.Sleep(50);
                    IntPtr hRetry = OpenEvent(EVENT_MODIFY_STATE, false, wakeName);
                    if (hRetry != IntPtr.Zero)
                    {
                        try
                        {
                            AllowSetForegroundWindow(ASFW_ANY);
                            SetEvent(hRetry);
                        }
                        finally
                        {
                            CloseHandle(hRetry);
                        }
                        break;
                    }
                }
                return true;
            }

            return false;
        }

        private static bool IsStandaloneConsole()
        {
            try
            {
                uint[] pids = new uint[4];
                uint count = GetConsoleProcessList(pids, (uint)pids.Length);
                return count == 1;
            }
            catch
            {
                return false;
            }
        }

        private static void HideOwnConsoleWindow()
        {
            try
            {
                IntPtr hWnd = GetConsoleWindow();
                if (hWnd != IntPtr.Zero)
                {
                    ShowWindow(hWnd, SW_HIDE);
                }
            }
            catch
            {
            }
        }

        private static bool OnConsoleCtrl(uint ctrlType)
        {
            if (ctrlType == CTRL_C_EVENT || ctrlType == CTRL_BREAK_EVENT)
            {
                return true;
            }

            if (ctrlType == CTRL_CLOSE_EVENT || ctrlType == CTRL_LOGOFF_EVENT || ctrlType == CTRL_SHUTDOWN_EVENT)
            {
                _closingRequested = true;
                Process child = null;
                lock (ChildLock)
                {
                    child = _childProc;
                }
                if (child != null)
                {
                    try
                    {
                        if (!child.HasExited)
                        {
                            child.WaitForExit(4500);
                        }
                    }
                    catch
                    {
                    }
                }
                return false;
            }

            return false;
        }

        private static void HoldOnCrash(string repoRoot, int exitCode, bool showLogPaths)
        {
            try
            {
                IntPtr hWnd = GetConsoleWindow();
                if (hWnd == IntPtr.Zero || !IsWindowVisible(hWnd))
                {
                    return;
                }
                if (Console.IsInputRedirected)
                {
                    return;
                }

                Console.Error.WriteLine();
                Console.Error.WriteLine("============================================================");
                Console.Error.WriteLine("  J.A.R.V.I.S. exited unexpectedly (exit code: " + exitCode + ")");
                if (showLogPaths && !string.IsNullOrEmpty(repoRoot))
                {
                    Console.Error.WriteLine("  Main log  : " + Path.Combine(repoRoot, "Data", "logs", "jarvis.log"));
                    Console.Error.WriteLine("  Crash log : " + Path.Combine(repoRoot, "Data", "logs", "faulthandler.log"));
                }
                Console.Error.WriteLine("============================================================");
                Console.Error.Write("Press any key to close this window...");
                Console.ReadKey(true);
            }
            catch
            {
            }
        }

        private static int Main(string[] args)
        {
            bool isRuntime = IsRuntimeLaunch(args);
            bool isTrayBoot = isRuntime && HasTrayFlag(args);
            bool isStandalone = IsStandaloneConsole();

            if (isRuntime || isStandalone)
            {
                try
                {
                    Console.Title = "Jarvis";
                }
                catch
                {
                }
            }

            string exePath = Assembly.GetExecutingAssembly().Location;
            string exeDir = Path.GetDirectoryName(exePath);
            DirectoryInfo dataDir = exeDir != null ? Directory.GetParent(exeDir) : null;
            DirectoryInfo repoDir = dataDir != null ? Directory.GetParent(dataDir.FullName) : null;

            if (repoDir == null)
            {
                Console.Error.WriteLine("Jarvis launcher could not resolve installation directory.");
                if (isStandalone && !isTrayBoot)
                {
                    HoldOnCrash(null, 1, false);
                }
                return 1;
            }

            string repoRoot = repoDir.FullName;

            if (isRuntime && TryWakeRunningInstance(repoRoot, isTrayBoot))
            {
                return 0;
            }

            if (isTrayBoot && isStandalone)
            {
                HideOwnConsoleWindow();
            }

            string pythonExe = Path.Combine(repoRoot, ".venv", "Scripts", "python.exe");
            string mainPy = Path.Combine(repoRoot, "main.py");

            if (!File.Exists(pythonExe))
            {
                Console.Error.WriteLine("Python virtual environment not found at: " + pythonExe);
                if (isStandalone && !isTrayBoot)
                {
                    HoldOnCrash(repoRoot, 1, false);
                }
                return 1;
            }

            if (!File.Exists(mainPy))
            {
                Console.Error.WriteLine("main.py not found at: " + mainPy);
                if (isStandalone && !isTrayBoot)
                {
                    HoldOnCrash(repoRoot, 1, false);
                }
                return 1;
            }

            StringBuilder argBuilder = new StringBuilder();
            argBuilder.Append(QuoteArg(mainPy));
            for (int i = 0; i < args.Length; i++)
            {
                argBuilder.Append(' ');
                argBuilder.Append(QuoteArg(args[i]));
            }

            _ctrlHandlerRef = new ConsoleCtrlDelegate(OnConsoleCtrl);
            try
            {
                SetConsoleCtrlHandler(_ctrlHandlerRef, true);
            }
            catch
            {
            }

            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = pythonExe;
            psi.Arguments = argBuilder.ToString();
            psi.WorkingDirectory = repoRoot;
            psi.UseShellExecute = false;

            int exitCode = 1;
            try
            {
                using (Process proc = Process.Start(psi))
                {
                    if (proc == null)
                    {
                        Console.Error.WriteLine("Failed to start Jarvis process.");
                        if (isStandalone && !isTrayBoot)
                        {
                            HoldOnCrash(repoRoot, 1, true);
                        }
                        return 1;
                    }

                    lock (ChildLock)
                    {
                        _childProc = proc;
                    }

                    try
                    {
                        proc.WaitForExit();
                        exitCode = proc.ExitCode;
                    }
                    finally
                    {
                        lock (ChildLock)
                        {
                            _childProc = null;
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("Failed to launch Jarvis: " + ex.Message);
                if (isStandalone && !isTrayBoot)
                {
                    HoldOnCrash(repoRoot, 1, true);
                }
                return 1;
            }

            if (isRuntime && isStandalone && !isTrayBoot && !_closingRequested && exitCode != 0)
            {
                HoldOnCrash(repoRoot, exitCode, true);
            }

            return exitCode;
        }
    }
}