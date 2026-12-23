// image-gallery · 桌面窗口（Windows）
// 无边框：页面头部即标题栏，页面自己发消息来拖动 / 缩放 / 关闭。
// 启动时检查 127.0.0.1:8199，没有服务就自动拉起仓库里的 gallery_server.py。
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

static class Program
{
    [DllImport("user32.dll")]
    static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    [STAThread]
    static void Main()
    {
        try { SetProcessDpiAwarenessContext(new IntPtr(-4)); }
        catch { try { SetProcessDPIAware(); } catch { } }

        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new GalleryForm());
    }
}

class GalleryForm : Form
{
    const string URL = "http://127.0.0.1:8199/image-gallery";
    const int PORT = 8199;

    WebView2 web;
    bool light;

    const int WM_NCLBUTTONDOWN = 0xA1;
    const int HTCAPTION = 2;
    const int HTLEFT = 10, HTRIGHT = 11, HTTOP = 12, HTTOPLEFT = 13,
              HTTOPRIGHT = 14, HTBOTTOM = 15, HTBOTTOMLEFT = 16, HTBOTTOMRIGHT = 17;

    [DllImport("user32.dll")]
    static extern bool ReleaseCapture();
    [DllImport("user32.dll")]
    static extern IntPtr SendMessage(IntPtr hWnd, int msg, int wParam, int lParam);
    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int val, int size);

    public GalleryForm()
    {
        Text = "图片库";
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.CenterScreen;
        Rectangle wa = Screen.PrimaryScreen.WorkingArea;
        Size = new Size((int)(wa.Width * 0.86), (int)(wa.Height * 0.88));
        MinimumSize = new Size(1000, 640);
        BackColor = Color.FromArgb(10, 10, 12);
        DoubleBuffered = true;
        KeyPreview = true;
        Padding = new Padding(0);
        try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

        web = new WebView2();
        web.Dock = DockStyle.Fill;
        web.DefaultBackgroundColor = Color.FromArgb(10, 10, 12);
        Controls.Add(web);

        Load += OnLoaded;
        FormClosing += OnClosing;
        KeyDown += OnKey;
        Resize += OnResize;
    }

    void OnResize(object sender, EventArgs e)
    {
        MaximizedBounds = Screen.FromControl(this).WorkingArea;
        RoundCorners();
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        base.OnPaint(e);
        Color line = light ? Color.FromArgb(210, 210, 218) : Color.FromArgb(38, 38, 46);
        using (Pen p = new Pen(line))
        {
            e.Graphics.DrawRectangle(p, 0, 0, Width - 1, Height - 1);
        }
    }

    /* 页面发来的指令：主题 / 拖动 / 最小化 / 最大化 / 关闭 / 缩放 / 定位 */
    void OnWebMessage(object sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        try
        {
            string json = e.WebMessageAsJson;
            if (json == null) return;

            if (json.IndexOf("\"theme\"") >= 0)
            {
                ApplyShellTheme(json.IndexOf("\"light\"") >= 0);
                return;
            }
            if (json.IndexOf("\"reveal\"") >= 0)
            {
                RevealInExplorer(json);
                return;
            }
            if (json.IndexOf("\"resize\"") >= 0)
            {
                int code = HTBOTTOMRIGHT;
                if (json.IndexOf("\"nw\"") >= 0) code = HTTOPLEFT;
                else if (json.IndexOf("\"ne\"") >= 0) code = HTTOPRIGHT;
                else if (json.IndexOf("\"sw\"") >= 0) code = HTBOTTOMLEFT;
                else if (json.IndexOf("\"se\"") >= 0) code = HTBOTTOMRIGHT;
                else if (json.IndexOf("\"n\"") >= 0) code = HTTOP;
                else if (json.IndexOf("\"s\"") >= 0) code = HTBOTTOM;
                else if (json.IndexOf("\"e\"") >= 0) code = HTRIGHT;
                else if (json.IndexOf("\"w\"") >= 0) code = HTLEFT;
                ReleaseCapture();
                SendMessage(Handle, WM_NCLBUTTONDOWN, code, 0);
                return;
            }
            if (json.IndexOf("\"win\"") >= 0)
            {
                if (json.IndexOf("\"drag\"") >= 0)
                {
                    ReleaseCapture();
                    SendMessage(Handle, WM_NCLBUTTONDOWN, HTCAPTION, 0);
                }
                else if (json.IndexOf("\"min\"") >= 0) WindowState = FormWindowState.Minimized;
                else if (json.IndexOf("\"max\"") >= 0)
                {
                    WindowState = WindowState == FormWindowState.Maximized
                        ? FormWindowState.Normal : FormWindowState.Maximized;
                }
                else if (json.IndexOf("\"close\"") >= 0) Close();
                return;
            }
        }
        catch (Exception ex) { Log("message failed: " + ex.Message); }
    }

    /* 页面要求「在资源管理器里定位某个文件」 */
    void RevealInExplorer(string json)
    {
        try
        {
            int k = json.IndexOf("\"path\"");
            if (k < 0) return;
            int c = json.IndexOf(':', k);
            int q1 = json.IndexOf('"', c + 1);
            int q2 = json.IndexOf('"', q1 + 1);
            if (q1 < 0 || q2 < 0) return;
            string p = json.Substring(q1 + 1, q2 - q1 - 1).Replace("\\\\", "\\");
            if (File.Exists(p))
            {
                Process.Start("explorer.exe", "/select,\"" + p + "\"");
            }
            else
            {
                string dir = Path.GetDirectoryName(p);
                if (!string.IsNullOrEmpty(dir) && Directory.Exists(dir))
                    Process.Start("explorer.exe", "\"" + dir + "\"");
            }
            Log("reveal -> " + p);
        }
        catch (Exception ex) { Log("reveal failed: " + ex.Message); }
    }

    void ApplyShellTheme(bool isLight)
    {
        light = isLight;
        Color bg = isLight ? Color.FromArgb(242, 242, 245) : Color.FromArgb(10, 10, 12);
        BackColor = bg;
        try { web.DefaultBackgroundColor = bg; } catch { }
        Invalidate();
    }

    void RoundCorners()
    {
        try
        {
            int pref = 2;
            DwmSetWindowAttribute(Handle, 33, ref pref, sizeof(int));
        }
        catch { }
    }

    static void Log(string s)
    {
        try
        {
            string dir = Path.GetDirectoryName(Application.ExecutablePath);
            File.AppendAllText(Path.Combine(dir, "image-gallery-app.log"),
                DateTime.Now.ToString("HH:mm:ss") + " " + s + Environment.NewLine);
        }
        catch { }
    }

    static bool PortOpen(int port, int ms)
    {
        try
        {
            using (TcpClient c = new TcpClient())
            {
                IAsyncResult r = c.BeginConnect("127.0.0.1", port, null, null);
                if (!r.AsyncWaitHandle.WaitOne(ms)) return false;
                c.EndConnect(r);
                return true;
            }
        }
        catch { return false; }
    }

    static string FindServerScript()
    {
        try
        {
            string exeDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
            string[] cands = {
                Path.Combine(exeDir, "gallery_server.py"),
                Path.GetFullPath(Path.Combine(exeDir, "..", "gallery_server.py")),
                Path.GetFullPath(Path.Combine(exeDir, "..", "..", "gallery_server.py")),
            };
            foreach (string p in cands)
                if (File.Exists(p)) return p;
        }
        catch { }
        return "";
    }

    static string FindPython()
    {
        string env = Environment.GetEnvironmentVariable("IMAGE_GALLERY_PYTHON");
        if (!string.IsNullOrEmpty(env) && File.Exists(env)) return env;

        string server = FindServerScript();
        if (!string.IsNullOrEmpty(server))
        {
            string root = Path.GetDirectoryName(server);
            string[] rel = {
                @"..\..\python_embeded\pythonw.exe",
                @"..\..\..\python_embeded\pythonw.exe",
                @"..\..\.venv\Scripts\pythonw.exe",
                @"..\..\venv\Scripts\pythonw.exe",
                @"..\..\..\.venv\Scripts\pythonw.exe",
                @"pythonw.exe",
            };
            foreach (string r in rel)
            {
                try
                {
                    string p = Path.GetFullPath(Path.Combine(root, r));
                    if (File.Exists(p)) return p;
                }
                catch { }
            }
        }

        string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
        foreach (string part in pathEnv.Split(';'))
        {
            string dir = part.Trim().Trim('"');
            if (dir.Length == 0) continue;
            try
            {
                string p = Path.Combine(dir, "pythonw.exe");
                if (File.Exists(p)) return p;
                p = Path.Combine(dir, "python.exe");
                if (File.Exists(p)) return p;
            }
            catch { }
        }
        return "";
    }

    static void StartServer()
    {
        try
        {
            string server = FindServerScript();
            if (string.IsNullOrEmpty(server)) { Log("gallery_server.py not found"); return; }
            string py = FindPython();
            if (string.IsNullOrEmpty(py)) { Log("python not found"); return; }
            ProcessStartInfo psi = new ProcessStartInfo(py, "\"" + server + "\"");
            psi.WorkingDirectory = Path.GetDirectoryName(server);
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.WindowStyle = ProcessWindowStyle.Hidden;
            Process.Start(psi);
            Log("server started: " + py + " " + server);
        }
        catch (Exception ex) { Log("start server failed: " + ex.Message); }
    }

    async void OnLoaded(object sender, EventArgs e)
    {
        RoundCorners();
        Log("window loaded");

        if (!PortOpen(PORT, 400))
        {
            StartServer();
            for (int i = 0; i < 60 && !PortOpen(PORT, 250); i++) { }
        }
        Log("port after wait: " + (PortOpen(PORT, 400) ? "open" : "closed"));
        if (!PortOpen(PORT, 400))
        {
            string server = FindServerScript();
            string msg = "图片库服务没有启动起来。\n\n"
                + (string.IsNullOrEmpty(server)
                    ? "没找到 gallery_server.py —— 请把 app 文件夹留在 image-gallery 目录里（不要单独挪走 exe）。"
                    : "没找到可用的 Python，或启动失败。\n可以安装 Python 并加入 PATH，或在 image-gallery 目录运行：\npython gallery_server.py\n查看报错；也可以改用 ComfyUI 插件方式打开。");
            MessageBox.Show(msg, "图片库", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return;
        }

        try
        {
            string dataDir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "ImageGallery", "WebView2");
            try { Directory.CreateDirectory(dataDir); }
            catch
            {
                dataDir = Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), "webview-data");
                Directory.CreateDirectory(dataDir);
            }
            Log("webview data dir: " + dataDir);
            CoreWebView2Environment env = await CoreWebView2Environment.CreateAsync(null, dataDir);
            await web.EnsureCoreWebView2Async(env);
            Log("webview ready");

            CoreWebView2Settings s = web.CoreWebView2.Settings;
            s.AreDevToolsEnabled = false;
            s.AreDefaultContextMenusEnabled = false;
            s.IsStatusBarEnabled = false;
            s.IsZoomControlEnabled = false;
            s.AreBrowserAcceleratorKeysEnabled = false;

            web.CoreWebView2.WebMessageReceived += OnWebMessage;
            web.Source = new Uri(URL);
            Log("navigated");
        }
        catch (Exception ex)
        {
            Log("webview init failed: " + ex.Message);
            MessageBox.Show("窗口初始化失败：\n" + ex.Message, "图片库",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    void OnKey(object sender, KeyEventArgs e)
    {
        if (e.KeyCode == Keys.F11)
        {
            WindowState = WindowState == FormWindowState.Maximized
                ? FormWindowState.Normal : FormWindowState.Maximized;
            e.Handled = true;
            return;
        }
        if (e.KeyCode == Keys.F5 || (e.Control && e.KeyCode == Keys.R))
        {
            try { web.Reload(); } catch { }
            e.Handled = true;
        }
    }

    void OnClosing(object sender, FormClosingEventArgs e)
    {
        try { if (web != null) web.Dispose(); } catch { }
        Log("closing");
    }
}
