// Peluncur "Studio Video AI.exe": menjalankan desktop.py dengan Python bawaan paket, tanpa jendela konsol.
// Dikompilasi oleh buat_paket.py memakai csc.exe bawaan Windows (.NET Framework 4, ada di semua Windows 10/11):
//   csc /nologo /target:winexe /optimize /win32icon:static\ikon.ico /out:"Studio Video AI.exe" alat\peluncur.cs
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;

[assembly: AssemblyTitle("Studio Video AI")]
[assembly: AssemblyProduct("Studio Video AI")]
[assembly: AssemblyDescription("Pembuat video dan film 3D")]
[assembly: AssemblyVersion("2.14.0.0")]
[assembly: AssemblyFileVersion("2.14.0.0")]

static class Peluncur
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr h, string text, string caption, uint type);

    [STAThread]
    static int Main()
    {
        string dir = AppDomain.CurrentDomain.BaseDirectory;
        string script = Path.Combine(dir, "desktop.py");
        string[] kandidat = {
            Path.Combine(dir, "runtime", "python", "pythonw.exe"),   // paket untuk tim
            Path.Combine(dir, ".venv", "Scripts", "pythonw.exe"),    // folder pengembangan
        };
        string py = null;
        foreach (string k in kandidat)
        {
            if (File.Exists(k)) { py = k; break; }
        }
        if (py == null || !File.Exists(script))
        {
            MessageBoxW(IntPtr.Zero,
                "Berkas aplikasi tidak lengkap.\n\nJalankan \"Studio Video AI.exe\" dari dalam folder aplikasinya " +
                "(jangan dipindahkan keluar sendirian). Kalau folder ini hasil salinan, salin ulang seluruh foldernya.",
                "Studio Video AI", 0x10);
            return 1;
        }
        try
        {
            ProcessStartInfo psi = new ProcessStartInfo(py, "\"" + script + "\"");
            psi.WorkingDirectory = dir;
            psi.UseShellExecute = false;
            psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            Process.Start(psi);
            return 0;
        }
        catch (Exception e)
        {
            MessageBoxW(IntPtr.Zero, "Studio Video AI tidak bisa dibuka:\n\n" + e.Message, "Studio Video AI", 0x10);
            return 1;
        }
    }
}
