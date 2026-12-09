// GiroWatch desktop application: its own window (Microsoft WebView2), a tray icon, and the GiroWatch scanner
// started and stopped with it. Built by installer\Build-Desktop.ps1 with the C# compiler that comes with Windows.
//
//   Program folder (%LOCALAPPDATA%\Programs\GiroWatch): GiroWatch.exe, the WebView2 files, runtime\ and app\
//   Data (%LOCALAPPDATA%\GiroWatch\data): settings, the person's name, history. WebView2 keeps its own files in
//   %LOCALAPPDATA%\GiroWatch\webview.
//
// Closing the window keeps GiroWatch scanning in the tray; right-click the tray icon and choose Quit to stop it.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

static class Program
{
    [STAThread]
    static void Main(string[] args)
    {
        // One GiroWatch per person: opening it again brings the existing window forward.
        bool first;
        string who = Environment.UserName;
        using (Mutex mutex = new Mutex(true, "GiroWatch.Desktop." + who, out first))
        {
            EventWaitHandle show = new EventWaitHandle(false, EventResetMode.AutoReset, "GiroWatch.Desktop.Show." + who);
            if (!first) { show.Set(); return; }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new MainWindow(show));
            GC.KeepAlive(mutex);
        }
    }
}

// The background GiroWatch program (Python) that scans the logs and serves the screens on 127.0.0.1 only.
class Scanner
{
    public readonly string ProgramDir = AppDomain.CurrentDomain.BaseDirectory;
    public readonly string DataDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"GiroWatch\data");
    Process process;
    public int Port;

    string SettingsPath { get { return Path.Combine(DataDir, "server_settings.json"); } }
    public string LogPath { get { return Path.Combine(DataDir, @"logs\girowatch.log"); } }

    // Only this person's desktop GiroWatch counts: it answers with a local user (no sign-in).
    public static bool IsOwn(int port)
    {
        try
        {
            HttpWebRequest request = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/api/account");
            request.Timeout = 1500;
            request.Proxy = null;
            using (WebResponse response = request.GetResponse())
            using (StreamReader reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8))
                return Regex.IsMatch(reader.ReadToEnd(), "\"local\"\\s*:\\s*true");
        }
        catch { return false; }
    }

    static bool PortFree(int port)
    {
        try
        {
            using (TcpClient client = new TcpClient())
            {
                IAsyncResult attempt = client.BeginConnect("127.0.0.1", port, null, null);
                bool connected = attempt.AsyncWaitHandle.WaitOne(300) && client.Connected;
                return !connected;
            }
        }
        catch { return true; }
    }

    public void Start()
    {
        if (!File.Exists(SettingsPath))
            throw new InvalidOperationException("GiroWatch is not set up for this user. Run GiroWatch-Setup.exe again.\n\n(" + SettingsPath + ")");
        string settings = File.ReadAllText(SettingsPath);
        Match saved = Regex.Match(settings, "\"port\"\\s*:\\s*(\\d+)");
        int port = saved.Success ? int.Parse(saved.Groups[1].Value) : 8765;
        // Another program (or another GiroWatch copy) on the port: move to the next free one and remember it.
        while (!PortFree(port) && !IsOwn(port)) port++;
        if (!saved.Success || int.Parse(saved.Groups[1].Value) != port)
            File.WriteAllText(SettingsPath, Regex.Replace(settings, "\"port\"\\s*:\\s*\\d+", "\"port\": " + port), new UTF8Encoding(false));
        Port = port;
        if (IsOwn(port)) return;  // Already scanning (for example after the window was reopened).

        ProcessStartInfo start = new ProcessStartInfo(Path.Combine(ProgramDir, @"runtime\pythonw.exe"),
            "\"" + Path.Combine(ProgramDir, @"app\run_server.py") + "\" \"" + DataDir + "\"");
        start.WorkingDirectory = Path.Combine(ProgramDir, "app");
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        process = Process.Start(start);
        for (int attempt = 0; attempt < 120; attempt++)
        {
            if (IsOwn(port)) return;
            if (process.HasExited) break;
            Thread.Sleep(250);
        }
        throw new InvalidOperationException("GiroWatch could not start its scanner.\n\nDetails are in:\n" + LogPath);
    }

    public void Stop()
    {
        try
        {
            if (process != null && !process.HasExited) { process.Kill(); process.WaitForExit(5000); return; }
            // Started by an earlier window: end whatever serves this person's GiroWatch port.
            if (Port > 0 && IsOwn(Port))
            {
                ProcessStartInfo stop = new ProcessStartInfo("powershell.exe",
                    "-NoProfile -Command \"Get-NetTCPConnection -LocalPort " + Port + " -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }\"");
                stop.CreateNoWindow = true;
                stop.UseShellExecute = false;
                Process.Start(stop).WaitForExit(10000);
            }
        }
        catch { }
    }
}

class MainWindow : Form
{
    readonly Scanner scanner = new Scanner();
    readonly WebView2 web = new WebView2();
    readonly NotifyIcon tray = new NotifyIcon();
    readonly Label status = new Label();
    readonly EventWaitHandle showSignal;
    bool quitting, toldAboutTray;

    public MainWindow(EventWaitHandle show)
    {
        showSignal = show;
        Text = "GiroWatch";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Rectangle screen = Screen.PrimaryScreen.WorkingArea;
        Size = new Size(Math.Min(1600, screen.Width * 9 / 10), Math.Min(1000, screen.Height * 9 / 10));
        MinimumSize = new Size(900, 600);
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(244, 245, 247);

        status.Text = "Starting GiroWatch…";
        status.Dock = DockStyle.Fill;
        status.TextAlign = ContentAlignment.MiddleCenter;
        status.Font = new Font("Segoe UI", 11f);
        status.ForeColor = Color.FromArgb(90, 100, 110);
        web.Dock = DockStyle.Fill;
        web.Visible = false;
        Controls.Add(web);
        Controls.Add(status);

        ContextMenuStrip menu = new ContextMenuStrip();
        menu.Items.Add("Open GiroWatch", null, delegate { ShowWindow(); });
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Quit GiroWatch (stop scanning)", null, delegate { Quit(); });
        tray.Icon = Icon;
        tray.Text = "GiroWatch";
        tray.ContextMenuStrip = menu;
        tray.Visible = true;
        tray.DoubleClick += delegate { ShowWindow(); };

        // Opening GiroWatch again from the Start menu or desktop shows this window.
        Thread listener = new Thread(delegate ()
        {
            while (true)
            {
                showSignal.WaitOne();
                try { BeginInvoke(new MethodInvoker(ShowWindow)); } catch { return; }
            }
        });
        listener.IsBackground = true;
        listener.Start();

        Load += async delegate { await StartUp(); };
    }

    async Task StartUp()
    {
        try
        {
            await Task.Run(new Action(scanner.Start));
            string webData = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"GiroWatch\webview");
            CoreWebView2Environment environment = await CoreWebView2Environment.CreateAsync(null, webData);
            await web.EnsureCoreWebView2Async(environment);
            web.CoreWebView2.Settings.IsStatusBarEnabled = false;
            web.CoreWebView2.Settings.AreDevToolsEnabled = false;
            // Links that open a new window go to the normal browser instead.
            web.CoreWebView2.NewWindowRequested += delegate (object sender, CoreWebView2NewWindowRequestedEventArgs e)
            {
                e.Handled = true;
                try { Process.Start(e.Uri); } catch { }
            };
            web.CoreWebView2.NavigationCompleted += delegate { status.Visible = false; web.Visible = true; };
            web.CoreWebView2.Navigate("http://127.0.0.1:" + scanner.Port + "/");
        }
        catch (WebView2RuntimeNotFoundException)
        {
            Fail("This PC is missing the Microsoft Edge WebView2 Runtime, which GiroWatch uses to draw its window.\n\nAsk IT to install it, then open GiroWatch again.");
        }
        catch (Exception error)
        {
            Fail(error.Message);
        }
    }

    void Fail(string message)
    {
        MessageBox.Show(this, message, "GiroWatch", MessageBoxButtons.OK, MessageBoxIcon.Error);
        Quit();
    }

    void ShowWindow()
    {
        Show();
        if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
        Activate();
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        // Closing the window keeps GiroWatch scanning in the tray; Quit stops it.
        if (!quitting && e.CloseReason == CloseReason.UserClosing)
        {
            e.Cancel = true;
            Hide();
            if (!toldAboutTray)
            {
                toldAboutTray = true;
                tray.ShowBalloonTip(4000, "GiroWatch is still scanning",
                    "It keeps watching the logs here. Right-click this icon and choose Quit to stop it.", ToolTipIcon.Info);
            }
            return;
        }
        base.OnFormClosing(e);
    }

    void Quit()
    {
        quitting = true;
        tray.Visible = false;
        scanner.Stop();
        Application.Exit();
    }
}
