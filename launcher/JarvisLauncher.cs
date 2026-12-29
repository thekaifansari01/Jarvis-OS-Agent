using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;

[assembly: AssemblyTitle("Jarvis")]
[assembly: AssemblyDescription("J.A.R.V.I.S. OS Agent Launcher")]
[assembly: AssemblyProduct("J.A.R.V.I.S. OS Agent")]
[assembly: AssemblyVersion("2.0.0.0")]
[assembly: AssemblyFileVersion("2.0.0.0")]

namespace JarvisLauncher
{
    internal static class Program
    {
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

        private static int Main(string[] args)
        {
            try
            {
                Console.Title = "Jarvis";
            }
            catch
            {
            }

            string exePath = Assembly.GetExecutingAssembly().Location;
            string exeDir = Path.GetDirectoryName(exePath);
            DirectoryInfo dataDir = exeDir != null ? Directory.GetParent(exeDir) : null;
            DirectoryInfo repoDir = dataDir != null ? Directory.GetParent(dataDir.FullName) : null;

            if (repoDir == null)
            {
                Console.Error.WriteLine("Jarvis launcher could not resolve installation directory.");
                return 1;
            }

            string repoRoot = repoDir.FullName;
            string pythonExe = Path.Combine(repoRoot, ".venv", "Scripts", "python.exe");
            string mainPy = Path.Combine(repoRoot, "main.py");

            if (!File.Exists(pythonExe))
            {
                Console.Error.WriteLine("Python virtual environment not found at: " + pythonExe);
                return 1;
            }

            if (!File.Exists(mainPy))
            {
                Console.Error.WriteLine("main.py not found at: " + mainPy);
                return 1;
            }

            StringBuilder argBuilder = new StringBuilder();
            argBuilder.Append(QuoteArg(mainPy));
            for (int i = 0; i < args.Length; i++)
            {
                argBuilder.Append(' ');
                argBuilder.Append(QuoteArg(args[i]));
            }

            Console.CancelKeyPress += delegate(object sender, ConsoleCancelEventArgs e)
            {
                e.Cancel = true;
            };

            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = pythonExe;
            psi.Arguments = argBuilder.ToString();
            psi.WorkingDirectory = repoRoot;
            psi.UseShellExecute = false;

            try
            {
                using (Process proc = Process.Start(psi))
                {
                    if (proc == null)
                    {
                        Console.Error.WriteLine("Failed to start Jarvis process.");
                        return 1;
                    }
                    proc.WaitForExit();
                    return proc.ExitCode;
                }
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("Failed to launch Jarvis: " + ex.Message);
                return 1;
            }
        }
    }
}
