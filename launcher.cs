// The .exe people double-click. It starts the Python app that sits beside it.
// The single-file download has the app inside as a zip, and unpacks it the first time.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

static class Launcher
{
    const string Build = "BUILD_ID";    // filled in by build.py; changes with every build

    [STAThread]
    static int Main()
    {
        string here = AppDomain.CurrentDomain.BaseDirectory;
        try
        {
            if (Assembly.GetExecutingAssembly().GetManifestResourceInfo("app.zip") != null)
            {
                here = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "APP_NAME");
                using (var one = new Mutex(false, "Local\\APP_NAME.Unpack"))    // two quick double-clicks
                {
                    try { one.WaitOne(); } catch (AbandonedMutexException) { }
                    try { if (!Prepare(here)) return 1; }
                    finally { one.ReleaseMutex(); }
                }
            }
            string python = Path.Combine(here, "runtime", "pythonw.exe");
            string script = Path.Combine(here, "app", "ui.py");
            if (!File.Exists(python) || !File.Exists(script))
                return Say("Some files are missing. Extract the whole zip into a folder first, then start the app from there.");
            // -E and -s: ignore any other Python settings on this computer.
            var start = new ProcessStartInfo(python, "-E -s -B \"" + script + "\"");
            start.UseShellExecute = false;
            start.WorkingDirectory = here;
            Process.Start(start);
            return 0;
        }
        catch (Exception error)
        {
            return Say("Windows would not start the app:\n" + error.Message);
        }
    }

    static int Say(string text)
    {
        MessageBox.Show(text, "APP_NAME", MessageBoxButtons.OK, MessageBoxIcon.Warning);
        return 1;
    }

    // Unpacks this version unless it is already there. Settings in app\*.json are kept.
    static bool Prepare(string home)
    {
        string marker = Path.Combine(home, "version.txt");
        if (File.Exists(marker) && File.ReadAllText(marker) == Build) return true;
        if (!File.Exists(marker) && Directory.Exists(home) && Directory.GetFileSystemEntries(home).Length > 0)
        {
            Say(home + " already exists and was not made by this app. Move or rename it, then try again.");
            return false;
        }
        foreach (string name in new[] { "Local\\APP_NAMEControl", "Local\\APP_NAME" })
        {
            Mutex running;
            if (Mutex.TryOpenExisting(name, out running))
            {
                running.Dispose();
                Say("Another version of APP_NAME is open. Quit it first (it may be beside the clock), then try again.");
                return false;
            }
        }

        Exception problem = null;
        using (var window = new Form())
        {
            window.Text = "APP_NAME";
            window.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            window.FormBorderStyle = FormBorderStyle.FixedDialog;
            window.ControlBox = false;
            window.StartPosition = FormStartPosition.CenterScreen;
            window.ClientSize = new Size(380, 90);
            window.Controls.Add(new Label { Text = "Getting ready. This happens once per version.", Left = 20, Top = 16, Width = 340, Height = 24 });
            window.Controls.Add(new ProgressBar { Style = ProgressBarStyle.Marquee, Left = 20, Top = 46, Width = 340, Height = 20 });
            bool done = false;
            window.FormClosing += (sender, e) => { if (!done) e.Cancel = true; };
            window.Shown += (sender, e) => new Thread(() =>
            {
                try { Unpack(home, marker); } catch (Exception error) { problem = error; }
                window.BeginInvoke((Action)(() => { done = true; window.Close(); }));
            }).Start();
            Application.Run(window);
        }
        if (problem == null) return true;
        Say("The app could not be unpacked to " + home + ":\n" + problem.Message);
        return false;
    }

    static void Unpack(string home, string marker)
    {
        Directory.CreateDirectory(home);
        File.WriteAllText(marker, "unpacking");     // if this is interrupted, the next start does it again
        string runtime = Path.Combine(home, "runtime"), app = Path.Combine(home, "app");
        if (Directory.Exists(runtime)) Directory.Delete(runtime, true);
        if (Directory.Exists(app))
            foreach (string old in Directory.GetFiles(app, "*.py")) File.Delete(old);

        using (Stream data = Assembly.GetExecutingAssembly().GetManifestResourceStream("app.zip"))
        using (var zip = new ZipArchive(data, ZipArchiveMode.Read))
            foreach (ZipArchiveEntry entry in zip.Entries)
            {
                // Everything in the zip is inside one folder; leave out that folder and the small .exe.
                string name = entry.FullName.Substring(entry.FullName.IndexOf('/') + 1);
                if (name == "" || name.EndsWith("/") || name == "APP_NAME.exe") continue;
                string target = Path.Combine(home, name.Replace('/', '\\'));
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                using (Stream from = entry.Open())
                using (Stream to = File.Create(target)) from.CopyTo(to);
            }
        File.WriteAllText(marker, Build);
    }
}
