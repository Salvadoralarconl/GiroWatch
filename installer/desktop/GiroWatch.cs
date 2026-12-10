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
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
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

// The thin strip across the top of the window: minimise / maximise / close on the right; the rest of it is
// the window's title bar (drag to move, Windows snapping, double-click to maximise, right-click for the menu).
class TitleStrip : Control
{
    public event Action<int> ButtonClicked;  // 0 minimise, 1 maximise / restore, 2 close
    public event Action DragStarted, DoubleClicked;
    public event Action<int> EdgeGrabbed;  // resize from the top edge: 12 top, 13 top-left, 14 top-right
    public bool Maximized;
    int hover = -1, pressed = -1;
    public const int StripHeight = 21;  // 14 px of it lies over the page's own top margin
    public const int PageMargin = 14;   // the page's top margin (.sonda-shell padding)
    const int ButtonWidth = 39, ButtonHeight = 21, Gap = 2, Edge = 3;

    public TitleStrip()
    {
        SetStyle(ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.ResizeRedraw, true);
        Height = StripHeight;
    }

    Rectangle ButtonBounds(int index)
    {
        int right = Width - Edge - (2 - index) * (ButtonWidth + Gap);
        return new Rectangle(right - ButtonWidth, (Height - ButtonHeight) / 2, ButtonWidth, ButtonHeight);
    }

    public int ButtonAt(Point point)
    {
        for (int i = 0; i < 3; i++) if (ButtonBounds(i).Contains(point)) return i;
        return -1;
    }

    int EdgeAt(Point point)
    {
        if (Maximized || point.Y >= 4 || ButtonAt(point) >= 0) return 0;
        return point.X < 8 ? 13 : point.X >= Width - 8 ? 14 : 12;
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        int now = ButtonAt(e.Location);
        if (now != hover) { hover = now; Invalidate(); }
        int edge = EdgeAt(e.Location);
        Cursor = edge == 12 ? Cursors.SizeNS : edge == 13 ? Cursors.SizeNWSE : edge == 14 ? Cursors.SizeNESW : Cursors.Default;
        base.OnMouseMove(e);
    }
    protected override void OnMouseLeave(EventArgs e) { hover = -1; pressed = -1; Invalidate(); base.OnMouseLeave(e); }
    protected override void OnMouseDown(MouseEventArgs e)
    {
        if (e.Button == MouseButtons.Left)
        {
            pressed = ButtonAt(e.Location);
            Invalidate();
            int edge = EdgeAt(e.Location);
            if (pressed < 0 && edge != 0) { if (EdgeGrabbed != null) EdgeGrabbed(edge); }
            else if (pressed < 0)
            {
                // Outside the buttons: a title bar. Drag to move (Windows snaps it), double-click to maximise.
                if (e.Clicks == 2) { if (DoubleClicked != null) DoubleClicked(); }
                else if (DragStarted != null) DragStarted();
            }
        }
        base.OnMouseDown(e);
    }
    protected override void OnMouseUp(MouseEventArgs e)
    {
        int was = pressed;
        pressed = -1;
        Invalidate();
        if (e.Button == MouseButtons.Left && was >= 0 && ButtonAt(e.Location) == was && ButtonClicked != null) ButtonClicked(was);
        base.OnMouseUp(e);
    }

    static GraphicsPath Rounded(Rectangle box, int radius)
    {
        GraphicsPath path = new GraphicsPath();
        int d = radius * 2;
        path.AddArc(box.Left, box.Top, d, d, 180, 90);
        path.AddArc(box.Right - d, box.Top, d, d, 270, 90);
        path.AddArc(box.Right - d, box.Bottom - d, d, d, 0, 90);
        path.AddArc(box.Left, box.Bottom - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.Clear(BackColor);
        g.SmoothingMode = SmoothingMode.AntiAlias;
        bool dark = BackColor.GetBrightness() < 0.4f;
        Color ink = dark ? Color.FromArgb(186, 199, 210) : Color.FromArgb(85, 101, 112);
        for (int i = 0; i < 3; i++)
        {
            Rectangle box = ButtonBounds(i);
            Color glyph = ink;
            if (hover == i)
            {
                Color fill = i == 2 ? Color.FromArgb(pressed == i ? 200 : 229, pressed == i ? 55 : 72, pressed == i ? 60 : 77)
                                    : dark ? Color.FromArgb(pressed == i ? 64 : 52, pressed == i ? 74 : 60, pressed == i ? 86 : 70)
                                           : Color.FromArgb(pressed == i ? 214 : 226, pressed == i ? 219 : 230, pressed == i ? 225 : 235);
                using (GraphicsPath path = Rounded(box, 5)) using (SolidBrush brush = new SolidBrush(fill)) g.FillPath(brush, path);
                glyph = i == 2 ? Color.White : dark ? Color.FromArgb(230, 237, 243) : Color.FromArgb(41, 55, 64);
            }
            float cx = box.Left + box.Width / 2f, cy = box.Top + box.Height / 2f;
            using (Pen pen = new Pen(glyph, 1.3f))
            {
                pen.StartCap = pen.EndCap = LineCap.Round;
                if (i == 0) g.DrawLine(pen, cx - 6, cy, cx + 6, cy);
                else if (i == 2) { g.DrawLine(pen, cx - 5, cy - 5, cx + 5, cy + 5); g.DrawLine(pen, cx + 5, cy - 5, cx - 5, cy + 5); }
                else if (!Maximized) using (GraphicsPath path = Rounded(new Rectangle((int)(cx - 6), (int)(cy - 6), 12, 12), 2)) g.DrawPath(pen, path);
                else
                {
                    using (GraphicsPath path = Rounded(new Rectangle((int)(cx - 6), (int)(cy - 3), 9, 9), 2)) g.DrawPath(pen, path);
                    g.DrawLine(pen, cx - 3, cy - 6, cx + 4, cy - 6);
                    g.DrawLine(pen, cx + 6, cy - 4, cx + 6, cy + 3);
                }
            }
        }
    }
}

// A soft shadow all around the window, so it stands out from what is behind it. Windows 10 drops its own
// shadow from a window with rounded corners, so this is a see-through, click-through layer just below it.
class ShadowWindow : Form
{
    public const int Spread = 18;   // how far the shadow reaches past the window
    const int Radius = 8;           // matches the window's rounded corners
    Size drawnFor;

    [DllImport("user32.dll")] static extern bool UpdateLayeredWindow(IntPtr window, IntPtr screenDc, ref Point position, ref Size size, IntPtr sourceDc, ref Point sourcePosition, int key, ref Blend blend, int flags);
    [DllImport("user32.dll")] static extern IntPtr GetDC(IntPtr window);
    [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr window, IntPtr dc);
    [DllImport("gdi32.dll")] static extern IntPtr CreateCompatibleDC(IntPtr dc);
    [DllImport("gdi32.dll")] static extern bool DeleteDC(IntPtr dc);
    [DllImport("gdi32.dll")] static extern IntPtr SelectObject(IntPtr dc, IntPtr item);
    [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr item);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, int flags);
    [StructLayout(LayoutKind.Sequential, Pack = 1)] struct Blend { public byte Op, Flags, Alpha, Format; }

    public ShadowWindow()
    {
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.Manual;
    }

    protected override CreateParams CreateParams
    {
        get
        {
            CreateParams value = base.CreateParams;
            value.ExStyle |= 0x80000 | 0x20 | 0x80 | 0x8000000;  // layered, click-through, no Alt+Tab, never focused
            return value;
        }
    }

    protected override bool ShowWithoutActivation { get { return true; } }

    // Put the shadow around (and just below) the window at its bounds.
    public void Follow(IntPtr window, Rectangle bounds)
    {
        Rectangle area = Rectangle.Inflate(bounds, Spread, Spread);
        area.Offset(0, 1);  // even all round, a touch lower
        if (area.Size != drawnFor) { Draw(area.Size); drawnFor = area.Size; }
        SetWindowPos(Handle, window, area.X, area.Y, area.Width, area.Height, 0x10 | 0x40);  // no activate, show
        Point position = area.Location, origin = Point.Empty;
        Size size = area.Size;
        Blend blend = new Blend { Op = 0, Flags = 0, Alpha = 255, Format = 1 };
        UpdateLayeredWindow(Handle, IntPtr.Zero, ref position, ref size, IntPtr.Zero, ref origin, 0, ref blend, 2);
        Showing = true;
    }

    // Shown with SetWindowPos, so Form.Visible doesn't know about it: track and hide it ourselves.
    public bool Showing { get; private set; }

    public void Conceal()
    {
        if (!Showing || !IsHandleCreated) return;
        SetWindowPos(Handle, IntPtr.Zero, 0, 0, 0, 0, 0x1 | 0x2 | 0x4 | 0x10 | 0x80);  // keep size, place and order; no activate; hide
        Showing = false;
    }

    void Draw(Size size)
    {
        using (Bitmap image = new Bitmap(size.Width, size.Height, PixelFormat.Format32bppPArgb))
        {
            BitmapData data = image.LockBits(new Rectangle(Point.Empty, size), ImageLockMode.WriteOnly, PixelFormat.Format32bppPArgb);
            int[] row = new int[size.Width];
            float left = Spread, top = Spread, right = size.Width - Spread, bottom = size.Height - Spread;
            for (int y = 0; y < size.Height; y++)
            {
                for (int x = 0; x < size.Width; x++)
                {
                    // Distance from the rounded window outline, fading out over Spread pixels.
                    float dx = Math.Max(Math.Max(left + Radius - (x + 0.5f), (x + 0.5f) - (right - Radius)), 0);
                    float dy = Math.Max(Math.Max(top + Radius - (y + 0.5f), (y + 0.5f) - (bottom - Radius)), 0);
                    float distance = (float)Math.Sqrt(dx * dx + dy * dy) - Radius;
                    // Clear under the window itself, so a shadow left behind for a moment is never a grey block.
                    float fade = distance < -2 ? 0 : distance <= 0 ? 1 : Math.Max(0, 1 - distance / Spread);
                    int alpha = (int)(46 * fade * fade);  // light: at most 18% black, easing out
                    row[x] = alpha << 24;                 // premultiplied black
                }
                Marshal.Copy(row, 0, data.Scan0 + y * data.Stride, size.Width);
            }
            image.UnlockBits(data);
            IntPtr screen = GetDC(IntPtr.Zero), memory = CreateCompatibleDC(screen);
            IntPtr bitmap = image.GetHbitmap(Color.FromArgb(0)), old = SelectObject(memory, bitmap);
            Point position = Location, origin = Point.Empty;
            Blend blend = new Blend { Op = 0, Flags = 0, Alpha = 255, Format = 1 };
            UpdateLayeredWindow(Handle, screen, ref position, ref size, memory, ref origin, 0, ref blend, 2);
            SelectObject(memory, old);
            DeleteObject(bitmap);
            DeleteDC(memory);
            ReleaseDC(IntPtr.Zero, screen);
        }
    }
}

// A frameless window: no Windows title bar or outline, rounded corners, a soft shadow, and its own thin title
// strip with minimise / maximise / close.
class MainWindow : Form
{
    readonly TitleStrip strip = new TitleStrip();
    readonly ShadowWindow shadow = new ShadowWindow();
    readonly Scanner scanner = new Scanner();
    readonly WebView2 web = new WebView2();
    readonly NotifyIcon tray = new NotifyIcon();
    readonly Label status = new Label();
    readonly EventWaitHandle showSignal;
    bool quitting, toldAboutTray;
    const int Grip = 6;        // invisible resize edge, in pixels
    const int Corner = 16;     // corner radius where Windows cannot round the window itself (Windows 10)

    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);
    [DllImport("gdi32.dll")] static extern IntPtr CreateRoundRectRgn(int left, int top, int right, int bottom, int width, int height);
    [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr region);
    [DllImport("user32.dll")] static extern bool ReleaseCapture();
    [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr window, int message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] static extern int GetSystemMetrics(int index);
    [DllImport("user32.dll")] static extern bool IsZoomed(IntPtr window);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr window);
    [StructLayout(LayoutKind.Sequential)] struct RECT { public int Left, Top, Right, Bottom; }

    // Where the window was last left (size, place, maximised), so it opens there again.
    static readonly string PlaceFile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "GiroWatch", "window.txt");

    static readonly bool Windows11 = Environment.OSVersion.Version.Major >= 10 && Environment.OSVersion.Version.Build >= 22000;

    public MainWindow(EventWaitHandle show)
    {
        showSignal = show;
        Text = "GiroWatch";
        // The full multi-size icon, so the taskbar and tray get sharp images at every size.
        string iconPath = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "girowatch.ico");
        Icon = File.Exists(iconPath) ? new Icon(iconPath) : Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        FormBorderStyle = FormBorderStyle.None;
        Padding = new Padding(Grip, TitleStrip.StripHeight - TitleStrip.PageMargin, Grip, Grip);
        MinimumSize = new Size(900, 600);
        StartPosition = FormStartPosition.Manual;
        RestorePlace();
        BackColor = Color.FromArgb(243, 243, 241);  // the page background, so the resize edge is invisible

        status.Text = "Starting GiroWatch…";
        status.Dock = DockStyle.Fill;
        status.TextAlign = ContentAlignment.MiddleCenter;
        status.Font = new Font("Segoe UI", 11f);
        status.ForeColor = Color.FromArgb(90, 100, 110);
        web.Dock = DockStyle.Fill;
        web.Visible = false;
        Controls.Add(web);
        Controls.Add(status);
        Controls.Add(strip);
        strip.BringToFront();  // over the page's own top margin
        strip.DragStarted += delegate
        {
            ReleaseCapture();
            SendMessage(Handle, 0xA1, (IntPtr)2, IntPtr.Zero);  // move like a title bar drag, with Windows snapping
        };
        strip.EdgeGrabbed += delegate (int edge)
        {
            ReleaseCapture();
            SendMessage(Handle, 0xA1, (IntPtr)edge, IntPtr.Zero);  // resize from the top edge
        };
        strip.DoubleClicked += delegate
        {
            WindowState = WindowState == FormWindowState.Maximized ? FormWindowState.Normal : FormWindowState.Maximized;
        };
        strip.BackColor = BackColor;
        strip.ButtonClicked += delegate (int button)
        {
            if (button == 0) WindowState = FormWindowState.Minimized;
            else if (button == 1) WindowState = WindowState == FormWindowState.Maximized ? FormWindowState.Normal : FormWindowState.Maximized;
            else Close();
        };

        ContextMenuStrip menu = new ContextMenuStrip();
        menu.Items.Add("Open GiroWatch", null, delegate { ShowWindow(); });
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Quit GiroWatch (stop scanning)", null, delegate { Quit(); });
        tray.Icon = File.Exists(iconPath) ? new Icon(iconPath, SystemInformation.SmallIconSize) : Icon;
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
        HandleCreated += delegate
        {
            if (Windows11) { int round = 2; DwmSetWindowAttribute(Handle, 33, ref round, sizeof(int)); }  // smooth rounded corners
        };
        Resize += delegate { FitWindow(); };
        Move += delegate { PlaceShadow(); };
        VisibleChanged += delegate { PlaceShadow(); };
        Activated += delegate { PlaceShadow(); };
    }

    // The shadow shows only around a normal, visible window.
    void PlaceShadow()
    {
        if (!IsHandleCreated) return;
        if (Visible && !IsZoomed(Handle) && !IsIconic(Handle)) shadow.Follow(Handle, Bounds);
        else shadow.Conceal();
    }

    // Open where it was last left; the first time, centred on the screen the mouse is on.
    void RestorePlace()
    {
        try
        {
            string[] parts = File.ReadAllText(PlaceFile).Trim().Split(',');
            Rectangle saved = new Rectangle(int.Parse(parts[0]), int.Parse(parts[1]), int.Parse(parts[2]), int.Parse(parts[3]));
            foreach (Screen each in Screen.AllScreens)
            {
                Rectangle seen = Rectangle.Intersect(each.WorkingArea, saved);
                if (seen.Width >= 200 && seen.Height >= 100)  // still on a connected screen
                {
                    Bounds = saved;
                    if (parts.Length > 4 && parts[4] == "max") WindowState = FormWindowState.Maximized;
                    return;
                }
            }
        }
        catch { }
        Rectangle area = Screen.FromPoint(Cursor.Position).WorkingArea;
        Size = new Size(Math.Min(1600, area.Width * 9 / 10), Math.Min(1000, area.Height * 9 / 10));
        Location = new Point(area.Left + (area.Width - Width) / 2, area.Top + (area.Height - Height) / 2);
    }

    void SavePlace()
    {
        try
        {
            if (WindowState == FormWindowState.Minimized) return;
            Rectangle place = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
            Directory.CreateDirectory(Path.GetDirectoryName(PlaceFile));
            File.WriteAllText(PlaceFile, place.X + "," + place.Y + "," + place.Width + "," + place.Height
                              + (WindowState == FormWindowState.Maximized ? ",max" : ""));
        }
        catch { }
    }

    // Keep the styles of a normal window (so Windows can snap, maximise, minimise and animate it),
    // but WM_NCCALCSIZE below removes its title bar and outline. ShadowWindow draws an even soft shadow.
    protected override CreateParams CreateParams
    {
        get
        {
            CreateParams value = base.CreateParams;
            value.Style |= 0x00C00000 | 0x00040000 | 0x00020000 | 0x00010000;  // caption, sizing frame, minimise, maximise

            return value;
        }
    }

    // Rounded corners on Windows 10, resize edge only when not maximised, and tell the page which button to show.
    void FitWindow()
    {
        bool maximized = IsHandleCreated ? IsZoomed(Handle) : WindowState == FormWindowState.Maximized;
        Padding = maximized ? new Padding(0, TitleStrip.StripHeight - TitleStrip.PageMargin, 0, 0) : new Padding(Grip, TitleStrip.StripHeight - TitleStrip.PageMargin, Grip, Grip);  // the strip covers the page's top margin
        if (!Windows11)
        {
            Region = maximized ? null : Region.FromHrgn(CreateRoundRectRgn(0, 0, Width + 1, Height + 1, Corner, Corner));
        }
        strip.Bounds = new Rectangle(Padding.Left, 0, ClientSize.Width - Padding.Horizontal, TitleStrip.StripHeight);
        strip.Maximized = maximized;
        strip.Invalidate();
        PlaceShadow();
    }

    // Resize from the invisible edge around the page.
    protected override void WndProc(ref Message m)
    {
        const int WM_NCHITTEST = 0x84, WM_NCCALCSIZE = 0x83, WM_NCACTIVATE = 0x86, WM_WINDOWPOSCHANGED = 0x47;
        if (m.Msg == WM_WINDOWPOSCHANGED) { base.WndProc(ref m); PlaceShadow(); return; }  // keep the shadow just below
        if (m.Msg == WM_NCCALCSIZE && m.WParam != IntPtr.Zero)
        {
            // No title bar or outline: the page fills the whole window. Maximised, Windows makes the window larger
            // than the screen by its (now hidden) frame, so pull the page back inside the screen.
            // Ask Windows: while maximising or restoring, WindowState still holds the old state.
            if (IsZoomed(Handle))
            {
                RECT rect = (RECT)Marshal.PtrToStructure(m.LParam, typeof(RECT));
                int x = GetSystemMetrics(32) + GetSystemMetrics(92), y = GetSystemMetrics(33) + GetSystemMetrics(92);
                rect.Left += x; rect.Right -= x; rect.Top += y; rect.Bottom -= y;
                Marshal.StructureToPtr(rect, m.LParam, false);
            }
            m.Result = IntPtr.Zero;
            return;
        }
        if (m.Msg == WM_NCACTIVATE)
        {
            m.LParam = new IntPtr(-1);  // don't let Windows paint its title bar when focus changes
            base.WndProc(ref m);
            return;
        }
        if (m.Msg == WM_NCHITTEST && WindowState != FormWindowState.Maximized)
        {
            int packed = m.LParam.ToInt32();
            Point point = PointToClient(new Point((short)(packed & 0xffff), (short)((packed >> 16) & 0xffff)));
            bool left = point.X < Grip, right = point.X >= ClientSize.Width - Grip;
            bool top = point.Y < Grip, bottom = point.Y >= ClientSize.Height - Grip;
            int hit = top && left ? 13 : top && right ? 14 : bottom && left ? 16 : bottom && right ? 17
                    : left ? 10 : right ? 11 : top ? 12 : bottom ? 15 : 0;
            if (hit != 0) { m.Result = (IntPtr)hit; return; }
        }
        base.WndProc(ref m);
    }

    // The page tells the window its background colour (light or dark), for the strip and the edges.
    void OnPageMessage(string message)
    {
        if (message.StartsWith("background:#") && message.Length == 18)
        {
            // The page's background (light or dark), so the resize edge around it matches.
            try { BackColor = ColorTranslator.FromHtml(message.Substring(11)); strip.BackColor = BackColor; strip.Invalidate(); } catch { }
        }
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
            // Tell the page it is the desktop app, so it reports its background colour.
            await web.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync("window.giroWatchDesktop = true;");
            web.CoreWebView2.WebMessageReceived += delegate (object sender, CoreWebView2WebMessageReceivedEventArgs e)
            {
                string message = null;
                try { message = e.TryGetWebMessageAsString(); } catch { }
                if (message != null) OnPageMessage(message);
            };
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
        SavePlace();
        OnFormClosingInner(e);
    }

    void OnFormClosingInner(FormClosingEventArgs e)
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
