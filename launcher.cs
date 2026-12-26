// The small .exe people double-click. It only starts the Python that sits beside it.
using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

static class Launcher
{
    [STAThread]
    static int Main()
    {
        string here = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(here, "runtime", "pythonw.exe");
        string script = Path.Combine(here, "app", "ui.py");
        if (!File.Exists(python) || !File.Exists(script))
        {
            MessageBox.Show("Some files are missing. Extract the whole zip into a folder first, " +
                            "then start the app from there.", "APP_NAME",
                            MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return 1;
        }
        try
        {
            // -E and -s: ignore any other Python settings on this computer.
            var start = new ProcessStartInfo(python, "-E -s -B \"" + script + "\"");
            start.UseShellExecute = false;
            start.WorkingDirectory = here;
            Process.Start(start);
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show("Windows would not start the app:\n" + error.Message, "APP_NAME",
                            MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
