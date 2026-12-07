// WardWidget.cs — Zero-dependency native Windows system-tray & interactive desktop pet widget
// for workstation-net-kit. Written in C# 5 for built-in .NET Framework 4.x csc.exe (Windows 10/11).
//
// Features & safeguards:
//   1. Strict single-instance lock via named Mutex (never spawns duplicate tray icons/pets).
//   2. Two seamless modes in one window: Interactive Floating Chibi Desktop Pet <-> Compact Status Card.
//   3. Real Windows System Tray NotifyIcon with live colored status icon & context menu.
//   4. Adaptive polling: 30s when visible, 120s when hidden to tray (+ pauses pet animations when hidden),
//      immediate refresh on restore if >10s stale.
//   5. Zero-flash async background probe via `python.exe -B bin/wnk-fleet-probe.py` (no CMD window flash).

using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Effects;
using System.Windows.Shapes;
using System.Windows.Threading;
using Forms = System.Windows.Forms;
using DrawIcon = System.Drawing.Icon;
using WpfBrush = System.Windows.Media.Brush;
using WpfColor = System.Windows.Media.Color;
using WpfPath = System.Windows.Shapes.Path;
using WpfPoint = System.Windows.Point;
using WpfSize = System.Windows.Size;

namespace WorkstationNetKit
{
    public class HostStatus
    {
        public string Id;
        public string Name;
        public string Platform;
        public bool Reachable;
        public bool Ok;
        public string Status;
        public int Port;
        public bool Listening;
        public bool ControllerOk;
        public string PinnedNow;
        public bool PinnedOk;
        public int AliveNodes;
        public bool FailClosedGroups;
        public string RouterKind;
        public string RouterState;
        public string TailscaleSource;
        public bool TailscaleExit;
        public bool RemoteBypassOk;
        public bool Ipv6Off;
        public string ExpectedCountry;
        public int ElapsedMs;
        public List<string> Issues;
    }

    public class FleetSnapshot
    {
        public int Total;
        public int OkCount;
        public int Warnings;
        public int Errors;
        public int ElapsedMs;
        public List<HostStatus> Hosts;
    }

    public class WardWindow : Window
    {
        private readonly string _repoDir;
        private readonly string _pythonExe;
        private readonly string _configPath;
        private readonly string _prefsPath;

        private Forms.NotifyIcon _trayIcon;
        private Forms.ToolStripMenuItem _menuMode;
        private Forms.ToolStripMenuItem _menuPin;

        private readonly DispatcherTimer _pollTimer;
        private readonly DispatcherTimer _animTimer;
        private readonly DispatcherTimer _petResetTimer;

        private bool _isPetMode = true;
        private bool _isPinned = true;
        private bool _isWindowVisible = true;
        private bool _isRefreshing = false;
        private bool _isPetted = false;
        private bool _isBlinking = false;
        private string _petBubble = null;
        private int _happyIdx = 0;
        private double _animPhase = 0.0;
        private int _blinkTicks = 0;
        private DateTime _lastSuccess = DateTime.MinValue;
        private FleetSnapshot _snapshot = null;
        private string _lastUpdatedText = "巡检结界中…";

        private readonly string[] _happyLines = new string[]
        {
            "结界稳稳哒～放心开工！",
            "摸摸头♡ 出口锁死零泄漏～",
            "本喵巡逻完毕，全线绿灯✨",
            "节点健康在线，继续加油喵～"
        };

        private Grid _rootGrid;
        private Canvas _petCanvas;
        private Border _bubbleBorder;
        private TextBlock _bubbleText;
        private Ellipse _pillDot;
        private TextBlock _pillText;
        private Border _cardShell;
        private Canvas _headerMascotCanvas;
        private TextBlock _cardTitle;
        private TextBlock _cardSub;
        private Border _cardBubbleBox;
        private TextBlock _cardBubbleText;
        private StackPanel _hostsPanel;

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool DestroyIcon(IntPtr hIcon);

        public WardWindow(string repoDir, string pythonExe, string configPath, string prefsPath)
        {
            _repoDir = repoDir;
            _pythonExe = pythonExe;
            _configPath = configPath;
            _prefsPath = prefsPath;

            LoadPrefs();

            Title = "workstation-net-kit";
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = System.Windows.Media.Brushes.Transparent;
            ShowInTaskbar = false;
            Topmost = _isPinned;
            ResizeMode = ResizeMode.NoResize;
            SizeToContent = SizeToContent.Manual;

            _rootGrid = new Grid();
            Content = _rootGrid;

            BuildTrayIcon();
            BuildContent();
            ApplyModeLayout(true);

            MouseLeftButtonDown += OnWindowDrag;

            _pollTimer = new DispatcherTimer();
            _pollTimer.Tick += delegate { TriggerRefresh(); };

            _animTimer = new DispatcherTimer();
            _animTimer.Interval = TimeSpan.FromMilliseconds(90);
            _animTimer.Tick += OnAnimTick;
            _animTimer.Start();

            _petResetTimer = new DispatcherTimer();
            _petResetTimer.Interval = TimeSpan.FromSeconds(3.2);
            _petResetTimer.Tick += delegate
            {
                _petResetTimer.Stop();
                _isPetted = false;
                _petBubble = null;
                UpdateUI();
            };

            Closing += delegate
            {
                _pollTimer.Stop();
                _animTimer.Stop();
                _petResetTimer.Stop();
                if (_trayIcon != null)
                {
                    _trayIcon.Visible = false;
                    _trayIcon.Dispose();
                }
            };

            ReschedulePoll();
            TriggerRefresh();
        }

        private void OnWindowDrag(object sender, MouseButtonEventArgs e)
        {
            if (e.LeftButton == MouseButtonState.Pressed)
            {
                try { DragMove(); } catch { }
            }
        }

        private void LoadPrefs()
        {
            try
            {
                if (File.Exists(_prefsPath))
                {
                    JavaScriptSerializer ser = new JavaScriptSerializer();
                    Dictionary<string, object> obj = ser.Deserialize<Dictionary<string, object>>(File.ReadAllText(_prefsPath, Encoding.UTF8));
                    if (obj != null)
                    {
                        if (obj.ContainsKey("pet_mode") && obj["pet_mode"] is bool) _isPetMode = (bool)obj["pet_mode"];
                        if (obj.ContainsKey("pinned") && obj["pinned"] is bool) _isPinned = (bool)obj["pinned"];
                    }
                }
            }
            catch { }
        }

        private void SavePrefs()
        {
            try
            {
                string dir = System.IO.Path.GetDirectoryName(_prefsPath);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                JavaScriptSerializer ser = new JavaScriptSerializer();
                Dictionary<string, object> obj = new Dictionary<string, object>();
                obj["pet_mode"] = _isPetMode;
                obj["pinned"] = _isPinned;
                File.WriteAllText(_prefsPath, ser.Serialize(obj), new UTF8Encoding(false));
            }
            catch { }
        }

        private string CurrentMood()
        {
            if (_snapshot == null) return "loading";
            if (_snapshot.Errors > 0 || _snapshot.OkCount < _snapshot.Total) return "alert";
            if (_snapshot.Warnings > 0) return "warn";
            return "happy";
        }

        private WpfColor MoodWpfColor(string mood)
        {
            if (mood == "happy") return WpfColor.FromRgb(40, 205, 142);
            if (mood == "warn") return WpfColor.FromRgb(245, 158, 11);
            if (mood == "alert") return WpfColor.FromRgb(244, 63, 94);
            return WpfColor.FromRgb(56, 189, 248);
        }

        private System.Drawing.Color MoodDrawColor(string mood)
        {
            if (mood == "happy") return System.Drawing.Color.FromArgb(255, 16, 185, 129);
            if (mood == "warn") return System.Drawing.Color.FromArgb(255, 245, 158, 11);
            if (mood == "alert") return System.Drawing.Color.FromArgb(255, 244, 63, 94);
            return System.Drawing.Color.FromArgb(255, 56, 189, 248);
        }

        private DrawIcon BuildStatusIcon(string mood)
        {
            using (Bitmap bmp = new Bitmap(16, 16))
            using (Graphics g = Graphics.FromImage(bmp))
            {
                g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
                g.Clear(System.Drawing.Color.Transparent);
                using (SolidBrush br = new SolidBrush(MoodDrawColor(mood)))
                {
                    g.FillEllipse(br, 1, 2, 13, 12);
                    // Cute tiny cat ears on tray icon
                    g.FillPolygon(br, new System.Drawing.Point[] {
                        new System.Drawing.Point(2, 6), new System.Drawing.Point(2, 1), new System.Drawing.Point(6, 3)
                    });
                    g.FillPolygon(br, new System.Drawing.Point[] {
                        new System.Drawing.Point(14, 6), new System.Drawing.Point(14, 1), new System.Drawing.Point(10, 3)
                    });
                }
                using (SolidBrush eye = new SolidBrush(System.Drawing.Color.White))
                {
                    g.FillEllipse(eye, 4, 6, 3, 3);
                    g.FillEllipse(eye, 9, 6, 3, 3);
                }
                IntPtr hIcon = bmp.GetHicon();
                try
                {
                    return (DrawIcon)DrawIcon.FromHandle(hIcon).Clone();
                }
                finally
                {
                    DestroyIcon(hIcon);
                }
            }
        }

        private void BuildTrayIcon()
        {
            _trayIcon = new Forms.NotifyIcon();
            _trayIcon.Icon = BuildStatusIcon("loading");
            _trayIcon.Text = "workstation-net-kit · 巡检中";
            _trayIcon.Visible = true;
            _trayIcon.MouseClick += delegate(object s, Forms.MouseEventArgs e)
            {
                if (e.Button == Forms.MouseButtons.Left)
                {
                    Dispatcher.BeginInvoke(new Action(ToggleVisible));
                }
            };

            Forms.ContextMenuStrip menu = new Forms.ContextMenuStrip();
            _menuMode = new Forms.ToolStripMenuItem("切换 萌宠 / 状态卡片");
            _menuMode.Click += delegate { Dispatcher.BeginInvoke(new Action(ToggleMode)); };
            menu.Items.Add(_menuMode);

            Forms.ToolStripMenuItem itemRefresh = new Forms.ToolStripMenuItem("立即刷新状态");
            itemRefresh.Click += delegate { Dispatcher.BeginInvoke(new Action(TriggerRefresh)); };
            menu.Items.Add(itemRefresh);

            _menuPin = new Forms.ToolStripMenuItem("窗口置顶");
            _menuPin.Checked = _isPinned;
            _menuPin.Click += delegate { Dispatcher.BeginInvoke(new Action(TogglePin)); };
            menu.Items.Add(_menuPin);

            Forms.ToolStripMenuItem itemHide = new Forms.ToolStripMenuItem("显示 / 收起到托盘");
            itemHide.Click += delegate { Dispatcher.BeginInvoke(new Action(ToggleVisible)); };
            menu.Items.Add(itemHide);

            menu.Items.Add(new Forms.ToolStripSeparator());

            Forms.ToolStripMenuItem itemQuit = new Forms.ToolStripMenuItem("退出 WardWidget");
            itemQuit.Click += delegate { Dispatcher.BeginInvoke(new Action(Close)); };
            menu.Items.Add(itemQuit);

            _trayIcon.ContextMenuStrip = menu;
        }

        private void BuildContent()
        {
            _rootGrid.Children.Clear();
            if (_isPetMode)
            {
                StackPanel sp = new StackPanel();
                sp.Orientation = Orientation.Vertical;
                sp.HorizontalAlignment = HorizontalAlignment.Center;
                sp.VerticalAlignment = VerticalAlignment.Bottom;
                sp.Margin = new Thickness(6);

                _bubbleBorder = new Border();
                _bubbleBorder.CornerRadius = new CornerRadius(10);
                _bubbleBorder.Padding = new Thickness(9, 4, 9, 4);
                _bubbleBorder.Margin = new Thickness(0, 0, 0, 4);
                _bubbleBorder.Background = new SolidColorBrush(WpfColor.FromArgb(230, 20, 28, 42));
                _bubbleBorder.BorderBrush = new SolidColorBrush(WpfColor.FromArgb(140, 244, 114, 182));
                _bubbleBorder.BorderThickness = new Thickness(1);
                _bubbleBorder.Visibility = Visibility.Hidden;
                _bubbleText = new TextBlock();
                _bubbleText.FontSize = 11;
                _bubbleText.Foreground = System.Windows.Media.Brushes.White;
                _bubbleText.TextAlignment = TextAlignment.Center;
                _bubbleText.TextWrapping = TextWrapping.Wrap;
                _bubbleBorder.Child = _bubbleText;
                sp.Children.Add(_bubbleBorder);

                _petCanvas = new Canvas();
                _petCanvas.Width = 116;
                _petCanvas.Height = 116;
                _petCanvas.Cursor = Cursors.Hand;
                _petCanvas.ToolTip = "点我摸头互动♡ · 点下方状态胶囊展开卡片";
                _petCanvas.MouseLeftButtonUp += delegate(object s, MouseButtonEventArgs e)
                {
                    e.Handled = true;
                    PetMascot();
                };
                sp.Children.Add(_petCanvas);

                StackPanel bar = new StackPanel();
                bar.Orientation = Orientation.Horizontal;
                bar.HorizontalAlignment = HorizontalAlignment.Center;
                bar.Margin = new Thickness(0, 4, 0, 0);

                Border pill = new Border();
                pill.CornerRadius = new CornerRadius(12);
                pill.Padding = new Thickness(10, 4, 10, 4);
                pill.Background = new SolidColorBrush(WpfColor.FromArgb(228, 17, 24, 39));
                pill.BorderBrush = new SolidColorBrush(WpfColor.FromArgb(140, 52, 211, 153));
                pill.BorderThickness = new Thickness(1);
                pill.Cursor = Cursors.Hand;
                pill.ToolTip = "点击展开详细状态卡片";
                pill.MouseLeftButtonUp += delegate(object s, MouseButtonEventArgs e)
                {
                    e.Handled = true;
                    ToggleMode();
                };
                StackPanel pillInner = new StackPanel();
                pillInner.Orientation = Orientation.Horizontal;
                _pillDot = new Ellipse();
                _pillDot.Width = 7;
                _pillDot.Height = 7;
                _pillDot.Margin = new Thickness(0, 0, 6, 0);
                _pillDot.VerticalAlignment = VerticalAlignment.Center;
                _pillText = new TextBlock();
                _pillText.FontSize = 11;
                _pillText.FontWeight = FontWeights.SemiBold;
                _pillText.Foreground = System.Windows.Media.Brushes.White;
                _pillText.FontFamily = new System.Windows.Media.FontFamily("Consolas, Segoe UI");
                pillInner.Children.Add(_pillDot);
                pillInner.Children.Add(_pillText);
                pill.Child = pillInner;
                bar.Children.Add(pill);

                Button btnRef = MakeSmallRoundBtn("↻", "立即刷新");
                btnRef.Margin = new Thickness(5, 0, 0, 0);
                btnRef.Click += delegate { TriggerRefresh(); };
                bar.Children.Add(btnRef);

                sp.Children.Add(bar);
                _rootGrid.Children.Add(sp);
            }
            else
            {
                _cardShell = new Border();
                _cardShell.CornerRadius = new CornerRadius(14);
                _cardShell.Background = new SolidColorBrush(WpfColor.FromArgb(242, 18, 25, 38));
                _cardShell.BorderBrush = new SolidColorBrush(WpfColor.FromArgb(120, 148, 163, 184));
                _cardShell.BorderThickness = new Thickness(1);
                _cardShell.Margin = new Thickness(8);
                _cardShell.Effect = new DropShadowEffect { Color = Colors.Black, BlurRadius = 14, ShadowDepth = 4, Opacity = 0.4 };

                DockPanel dock = new DockPanel();
                dock.Margin = new Thickness(12, 10, 12, 10);

                // Header
                Grid hdr = new Grid();
                hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                DockPanel.SetDock(hdr, Dock.Top);

                _headerMascotCanvas = new Canvas();
                _headerMascotCanvas.Width = 48;
                _headerMascotCanvas.Height = 48;
                _headerMascotCanvas.Cursor = Cursors.Hand;
                _headerMascotCanvas.ToolTip = "摸摸结界喵♡";
                _headerMascotCanvas.MouseLeftButtonUp += delegate(object s, MouseButtonEventArgs e)
                {
                    e.Handled = true;
                    PetMascot();
                };
                Grid.SetColumn(_headerMascotCanvas, 0);
                hdr.Children.Add(_headerMascotCanvas);

                StackPanel titles = new StackPanel();
                titles.VerticalAlignment = VerticalAlignment.Center;
                titles.Margin = new Thickness(8, 0, 6, 0);
                _cardTitle = new TextBlock();
                _cardTitle.FontSize = 13;
                _cardTitle.FontWeight = FontWeights.Bold;
                _cardTitle.Foreground = System.Windows.Media.Brushes.White;
                _cardSub = new TextBlock();
                _cardSub.FontSize = 10.5;
                _cardSub.Foreground = new SolidColorBrush(WpfColor.FromRgb(148, 163, 184));
                _cardSub.FontFamily = new System.Windows.Media.FontFamily("Consolas, Segoe UI");
                titles.Children.Add(_cardTitle);
                titles.Children.Add(_cardSub);
                Grid.SetColumn(titles, 1);
                hdr.Children.Add(titles);

                StackPanel acts = new StackPanel();
                acts.Orientation = Orientation.Horizontal;
                acts.VerticalAlignment = VerticalAlignment.Center;
                Button btnPet = MakeSmallRoundBtn("🐾", "切回迷你桌面萌宠形态");
                btnPet.Click += delegate { ToggleMode(); };
                Button btnPin = MakeSmallRoundBtn("📌", "切换置顶");
                btnPin.Margin = new Thickness(4, 0, 0, 0);
                btnPin.Click += delegate { TogglePin(); };
                Button btnRef = MakeSmallRoundBtn("↻", "立即刷新");
                btnRef.Margin = new Thickness(4, 0, 0, 0);
                btnRef.Click += delegate { TriggerRefresh(); };
                Button btnHide = MakeSmallRoundBtn("—", "收起到系统托盘（120s 省电轮询）");
                btnHide.Margin = new Thickness(4, 0, 0, 0);
                btnHide.Click += delegate { HideToTray(); };
                acts.Children.Add(btnPet);
                acts.Children.Add(btnPin);
                acts.Children.Add(btnRef);
                acts.Children.Add(btnHide);
                Grid.SetColumn(acts, 2);
                hdr.Children.Add(acts);
                dock.Children.Add(hdr);

                // Pet dialogue banner inside card
                _cardBubbleBox = new Border();
                _cardBubbleBox.CornerRadius = new CornerRadius(8);
                _cardBubbleBox.Padding = new Thickness(9, 5, 9, 5);
                _cardBubbleBox.Margin = new Thickness(0, 7, 0, 0);
                _cardBubbleBox.Background = new SolidColorBrush(WpfColor.FromArgb(45, 244, 114, 182));
                _cardBubbleBox.BorderBrush = new SolidColorBrush(WpfColor.FromArgb(110, 244, 114, 182));
                _cardBubbleBox.BorderThickness = new Thickness(1);
                _cardBubbleBox.Visibility = Visibility.Collapsed;
                _cardBubbleText = new TextBlock();
                _cardBubbleText.FontSize = 11;
                _cardBubbleText.Foreground = System.Windows.Media.Brushes.White;
                _cardBubbleBox.Child = _cardBubbleText;
                DockPanel.SetDock(_cardBubbleBox, Dock.Top);
                dock.Children.Add(_cardBubbleBox);

                // Footer
                DockPanel foot = new DockPanel();
                foot.Margin = new Thickness(0, 8, 0, 0);
                TextBlock footHint = new TextBlock();
                footHint.Text = "workstation-net-kit · 单实例";
                footHint.FontSize = 10.5;
                footHint.Foreground = new SolidColorBrush(WpfColor.FromRgb(125, 145, 175));
                footHint.VerticalAlignment = VerticalAlignment.Center;
                DockPanel.SetDock(footHint, Dock.Left);
                foot.Children.Add(footHint);

                Button btnQuit = new Button();
                btnQuit.Content = "退出";
                btnQuit.FontSize = 11;
                btnQuit.Padding = new Thickness(8, 2, 8, 2);
                btnQuit.Background = System.Windows.Media.Brushes.Transparent;
                btnQuit.BorderThickness = new Thickness(0);
                btnQuit.Foreground = new SolidColorBrush(WpfColor.FromRgb(148, 163, 184));
                btnQuit.Cursor = Cursors.Hand;
                btnQuit.Click += delegate { Close(); };
                DockPanel.SetDock(btnQuit, Dock.Right);
                foot.Children.Add(btnQuit);
                DockPanel.SetDock(foot, Dock.Bottom);
                dock.Children.Add(foot);

                // Hosts scroll list
                ScrollViewer sc = new ScrollViewer();
                sc.VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
                sc.Margin = new Thickness(0, 8, 0, 0);
                _hostsPanel = new StackPanel();
                sc.Content = _hostsPanel;
                dock.Children.Add(sc);

                _cardShell.Child = dock;
                _rootGrid.Children.Add(_cardShell);
            }
            UpdateUI();
        }

        private Button MakeSmallRoundBtn(string text, string tip)
        {
            Button b = new Button();
            b.Content = text;
            b.ToolTip = tip;
            b.Width = 24;
            b.Height = 24;
            b.FontSize = 11;
            b.Foreground = System.Windows.Media.Brushes.White;
            b.Background = new SolidColorBrush(WpfColor.FromArgb(200, 30, 41, 59));
            b.BorderBrush = new SolidColorBrush(WpfColor.FromArgb(110, 148, 163, 184));
            b.BorderThickness = new Thickness(1);
            b.Cursor = Cursors.Hand;
            return b;
        }

        private void ApplyModeLayout(bool initial)
        {
            Rect wa = SystemParameters.WorkArea;
            double newW = _isPetMode ? 210 : 374;
            double newH = _isPetMode ? 222 : 410;
            if (!initial)
            {
                double rightEdge = Left + Width;
                double bottomEdge = Top + Height;
                Width = newW;
                Height = newH;
                Left = Math.Max(wa.Left + 8, Math.Min(wa.Right - newW - 12, rightEdge - newW));
                Top = Math.Max(wa.Top + 8, Math.Min(wa.Bottom - newH - 12, bottomEdge - newH));
            }
            else
            {
                Width = newW;
                Height = newH;
                Left = wa.Right - newW - 18;
                Top = wa.Bottom - newH - 18;
            }
        }

        private void ToggleMode()
        {
            _isPetMode = !_isPetMode;
            SavePrefs();
            BuildContent();
            ApplyModeLayout(false);
        }

        private void TogglePin()
        {
            _isPinned = !_isPinned;
            Topmost = _isPinned;
            if (_menuPin != null) _menuPin.Checked = _isPinned;
            SavePrefs();
        }

        private void HideToTray()
        {
            Hide();
            _isWindowVisible = false;
            _animTimer.Stop();
            ReschedulePoll();
        }

        private void ToggleVisible()
        {
            if (_isWindowVisible && Visibility == Visibility.Visible)
            {
                HideToTray();
            }
            else
            {
                Show();
                Activate();
                _isWindowVisible = true;
                _animTimer.Start();
                ReschedulePoll();
                if ((DateTime.Now - _lastSuccess).TotalSeconds > 10.0)
                {
                    TriggerRefresh();
                }
            }
        }

        private void PetMascot()
        {
            _petResetTimer.Stop();
            _isPetted = true;
            string mood = CurrentMood();
            if (mood == "happy")
            {
                _petBubble = _happyLines[_happyIdx % _happyLines.Length];
                _happyIdx++;
            }
            else if (mood == "warn")
            {
                _petBubble = "有一点小提醒喵，点开看看～";
            }
            else if (mood == "alert")
            {
                _petBubble = "喵呜！检测到告警，快点展开修好！";
            }
            else
            {
                _petBubble = "正在竖起耳朵听结界信号…";
            }
            _petResetTimer.Start();
            UpdateUI();
        }

        private void OnAnimTick(object sender, EventArgs e)
        {
            _animPhase += 0.18;
            _blinkTicks++;
            if (_blinkTicks == 44) _isBlinking = true;
            else if (_blinkTicks >= 46) { _isBlinking = false; _blinkTicks = 0; }
            DrawCurrentMascot();
        }

        private void DrawCurrentMascot()
        {
            if (_isPetMode && _petCanvas != null)
            {
                DrawMascot(_petCanvas, 116);
            }
            else if (!_isPetMode && _headerMascotCanvas != null)
            {
                DrawMascot(_headerMascotCanvas, 48);
            }
        }

        private void DrawMascot(Canvas c, double sz)
        {
            c.Children.Clear();
            string mood = CurrentMood();
            WpfColor halo = MoodWpfColor(mood);
            WpfColor sakura = WpfColor.FromRgb(244, 114, 182);
            WpfColor cyan = WpfColor.FromRgb(56, 189, 248);
            WpfColor fur = WpfColor.FromRgb(252, 248, 244);
            WpfColor ink = WpfColor.FromRgb(30, 41, 59);

            double s = sz / 100.0;
            double bobY = Math.Sin(_animPhase) * 2.8 * s;
            double tailSwing = Math.Sin(_animPhase * 1.15) * 4.5;

            // Soft guardian aura
            Ellipse aura = new Ellipse();
            aura.Width = 92 * s;
            aura.Height = 92 * s;
            aura.Fill = new SolidColorBrush(WpfColor.FromArgb(mood == "alert" ? (byte)64 : (byte)40, halo.R, halo.G, halo.B));
            Canvas.SetLeft(aura, 4 * s);
            Canvas.SetTop(aura, 4 * s);
            c.Children.Add(aura);

            // Dashed halo ring
            Ellipse ring = new Ellipse();
            ring.Width = 86 * s;
            ring.Height = 86 * s;
            ring.Stroke = new SolidColorBrush(WpfColor.FromArgb(190, halo.R, halo.G, halo.B));
            ring.StrokeThickness = Math.Max(1.2, 2.0 * s);
            ring.StrokeDashArray = new DoubleCollection(new double[] { 4, 3 });
            Canvas.SetLeft(ring, 7 * s);
            Canvas.SetTop(ring, 7 * s);
            c.Children.Add(ring);

            // Tail
            WpfPath tail = new WpfPath();
            PathGeometry tg = new PathGeometry();
            PathFigure tf = new PathFigure();
            tf.StartPoint = new WpfPoint(66 * s, 77 * s + bobY);
            tf.Segments.Add(new QuadraticBezierSegment(
                new WpfPoint(85 * s, 76 * s + bobY),
                new WpfPoint((84 + tailSwing) * s, (57 - tailSwing * 0.4) * s + bobY),
                true
            ));
            tg.Figures.Add(tf);
            tail.Data = tg;
            tail.Stroke = new SolidColorBrush(fur);
            tail.StrokeThickness = 6.5 * s;
            tail.StrokeStartLineCap = PenLineCap.Round;
            tail.StrokeEndLineCap = PenLineCap.Round;
            c.Children.Add(tail);

            // Body
            System.Windows.Shapes.Rectangle body = new System.Windows.Shapes.Rectangle();
            body.Width = 38 * s;
            body.Height = 28 * s;
            body.RadiusX = 13 * s;
            body.RadiusY = 13 * s;
            body.Fill = new SolidColorBrush(fur);
            body.Stroke = new SolidColorBrush(ink);
            body.StrokeThickness = Math.Max(1.0, 1.8 * s);
            Canvas.SetLeft(body, 31 * s);
            Canvas.SetTop(body, 61 * s + bobY);
            c.Children.Add(body);

            // Left & Right Cat Ears
            AddPoly(c, new double[,] { { 26, 40 }, { 22, 16 }, { 43, 27 } }, s, bobY, fur, ink, 1.8);
            AddPoly(c, new double[,] { { 27.5, 36 }, { 25.5, 22 }, { 38, 29 } }, s, bobY, WpfColor.FromArgb(165, sakura.R, sakura.G, sakura.B), Colors.Transparent, 0);
            AddPoly(c, new double[,] { { 74, 40 }, { 78, 16 }, { 57, 27 } }, s, bobY, fur, ink, 1.8);
            AddPoly(c, new double[,] { { 72.5, 36 }, { 74.5, 22 }, { 62, 29 } }, s, bobY, WpfColor.FromArgb(165, sakura.R, sakura.G, sakura.B), Colors.Transparent, 0);

            // Head
            Ellipse head = new Ellipse();
            head.Width = 58 * s;
            head.Height = 46 * s;
            head.Fill = new SolidColorBrush(fur);
            head.Stroke = new SolidColorBrush(ink);
            head.StrokeThickness = Math.Max(1.0, 1.9 * s);
            Canvas.SetLeft(head, 21 * s);
            Canvas.SetTop(head, 24 * s + bobY);
            c.Children.Add(head);

            // Cyber hairpin
            AddPoly(c, new double[,] { { 63, 28 }, { 72, 26 }, { 68, 33 } }, s, bobY, cyan, Colors.Transparent, 0);

            // Cyan ribbon & sakura bell
            System.Windows.Shapes.Rectangle scarf = new System.Windows.Shapes.Rectangle();
            scarf.Width = 32 * s;
            scarf.Height = 7 * s;
            scarf.RadiusX = 3.5 * s;
            scarf.RadiusY = 3.5 * s;
            scarf.Fill = new SolidColorBrush(cyan);
            Canvas.SetLeft(scarf, 34 * s);
            Canvas.SetTop(scarf, 64 * s + bobY);
            c.Children.Add(scarf);

            Ellipse bell = new Ellipse();
            bell.Width = 8 * s;
            bell.Height = 8 * s;
            bell.Fill = new SolidColorBrush(sakura);
            bell.Stroke = System.Windows.Media.Brushes.White;
            bell.StrokeThickness = Math.Max(0.8, 1.0 * s);
            Canvas.SetLeft(bell, 46 * s);
            Canvas.SetTop(bell, 67 * s + bobY);
            c.Children.Add(bell);

            // Blush
            byte blushA = _isPetted ? (byte)170 : (byte)95;
            AddEllipse(c, 27, 51, 9, 4.8, s, bobY, WpfColor.FromArgb(blushA, sakura.R, sakura.G, sakura.B));
            AddEllipse(c, 64, 51, 9, 4.8, s, bobY, WpfColor.FromArgb(blushA, sakura.R, sakura.G, sakura.B));

            // Eyes
            if (_isPetted || _isBlinking)
            {
                AddArc(c, 33, 47, 38, 40.5, 43, 47, s, bobY, ink, 2.3);
                AddArc(c, 57, 47, 62, 40.5, 67, 47, s, bobY, ink, 2.3);
            }
            else if (mood == "alert")
            {
                AddPolyline(c, new double[,] { { 33, 42 }, { 42, 46 }, { 33, 50 } }, s, bobY, ink, 2.3);
                AddPolyline(c, new double[,] { { 67, 42 }, { 58, 46 }, { 67, 50 } }, s, bobY, ink, 2.3);
            }
            else
            {
                double[] eyeXs = new double[] { 38.0, 62.0 };
                for (int i = 0; i < eyeXs.Length; i++)
                {
                    double cx = eyeXs[i];
                    AddEllipse(c, cx - 4.4, 41.2, 8.8, 10.2, s, bobY, ink);
                    AddEllipse(c, cx - 2.9, 46.2, 5.8, 4.2, s, bobY, halo);
                    AddEllipse(c, cx - 2.3, 42.3, 2.8, 2.8, s, bobY, Colors.White);
                    AddEllipse(c, cx + 0.9, 47.2, 1.5, 1.5, s, bobY, Colors.White);
                }
            }

            // Cat mouth
            AddArc(c, 44.5, 54.5, 47.2, 58.2, 50, 54.5, s, bobY, ink, 1.7);
            AddArc(c, 50, 54.5, 52.8, 58.2, 55.5, 54.5, s, bobY, ink, 1.7);

            // Paws
            AddStrokedEllipse(c, 36, 78, 9, 6.5, s, bobY, fur, ink, 1.4);
            AddStrokedEllipse(c, 55, 78, 9, 6.5, s, bobY, fur, ink, 1.4);

            // Pet heart & alert badge
            if (_isPetted)
            {
                TextBlock heart = new TextBlock();
                heart.Text = "♡";
                heart.FontSize = Math.Max(11, 18 * s);
                heart.FontWeight = FontWeights.Bold;
                heart.Foreground = new SolidColorBrush(sakura);
                Canvas.SetLeft(heart, 74 * s);
                Canvas.SetTop(heart, 6 * s + bobY);
                c.Children.Add(heart);
            }
            if (mood == "alert")
            {
                AddStrokedEllipse(c, 74, 4, 21, 21, s, 0, WpfColor.FromRgb(225, 29, 72), Colors.White, 1.5);
                TextBlock bang = new TextBlock();
                bang.Text = "!";
                bang.FontSize = Math.Max(10, 15 * s);
                bang.FontWeight = FontWeights.ExtraBold;
                bang.Foreground = System.Windows.Media.Brushes.White;
                Canvas.SetLeft(bang, 81.5 * s);
                Canvas.SetTop(bang, 5.5 * s);
                c.Children.Add(bang);
            }
        }

        private static void AddPoly(Canvas c, double[,] pts, double s, double dy, WpfColor fill, WpfColor stroke, double sw)
        {
            Polygon p = new Polygon();
            PointCollection pc = new PointCollection();
            for (int i = 0; i < pts.GetLength(0); i++)
            {
                pc.Add(new WpfPoint(pts[i, 0] * s, pts[i, 1] * s + dy));
            }
            p.Points = pc;
            p.Fill = new SolidColorBrush(fill);
            if (sw > 0)
            {
                p.Stroke = new SolidColorBrush(stroke);
                p.StrokeThickness = Math.Max(0.9, sw * s);
                p.StrokeLineJoin = PenLineJoin.Round;
            }
            c.Children.Add(p);
        }

        private static void AddEllipse(Canvas c, double x, double y, double w, double h, double s, double dy, WpfColor fill)
        {
            Ellipse el = new Ellipse();
            el.Width = w * s;
            el.Height = h * s;
            el.Fill = new SolidColorBrush(fill);
            Canvas.SetLeft(el, x * s);
            Canvas.SetTop(el, y * s + dy);
            c.Children.Add(el);
        }

        private static void AddStrokedEllipse(Canvas c, double x, double y, double w, double h, double s, double dy, WpfColor fill, WpfColor stroke, double sw)
        {
            Ellipse el = new Ellipse();
            el.Width = w * s;
            el.Height = h * s;
            el.Fill = new SolidColorBrush(fill);
            el.Stroke = new SolidColorBrush(stroke);
            el.StrokeThickness = Math.Max(0.9, sw * s);
            Canvas.SetLeft(el, x * s);
            Canvas.SetTop(el, y * s + dy);
            c.Children.Add(el);
        }

        private static void AddArc(Canvas c, double x1, double y1, double cx, double cy, double x2, double y2, double s, double dy, WpfColor stroke, double sw)
        {
            WpfPath p = new WpfPath();
            PathGeometry g = new PathGeometry();
            PathFigure f = new PathFigure();
            f.StartPoint = new WpfPoint(x1 * s, y1 * s + dy);
            f.Segments.Add(new QuadraticBezierSegment(new WpfPoint(cx * s, cy * s + dy), new WpfPoint(x2 * s, y2 * s + dy), true));
            g.Figures.Add(f);
            p.Data = g;
            p.Stroke = new SolidColorBrush(stroke);
            p.StrokeThickness = Math.Max(1.0, sw * s);
            p.StrokeStartLineCap = PenLineCap.Round;
            p.StrokeEndLineCap = PenLineCap.Round;
            c.Children.Add(p);
        }

        private static void AddPolyline(Canvas c, double[,] pts, double s, double dy, WpfColor stroke, double sw)
        {
            Polyline pl = new Polyline();
            PointCollection pc = new PointCollection();
            for (int i = 0; i < pts.GetLength(0); i++)
            {
                pc.Add(new WpfPoint(pts[i, 0] * s, pts[i, 1] * s + dy));
            }
            pl.Points = pc;
            pl.Stroke = new SolidColorBrush(stroke);
            pl.StrokeThickness = Math.Max(1.0, sw * s);
            pl.StrokeStartLineCap = PenLineCap.Round;
            pl.StrokeEndLineCap = PenLineCap.Round;
            pl.StrokeLineJoin = PenLineJoin.Round;
            c.Children.Add(pl);
        }

        private void ReschedulePoll()
        {
            _pollTimer.Stop();
            _pollTimer.Interval = TimeSpan.FromSeconds(_isWindowVisible ? 30 : 120);
            _pollTimer.Start();
        }

        private void TriggerRefresh()
        {
            if (_isRefreshing) return;
            _isRefreshing = true;
            UpdateUI();

            ThreadPool.QueueUserWorkItem(delegate
            {
                FleetSnapshot parsed = null;
                string errText = null;
                try
                {
                    string script = System.IO.Path.Combine(_repoDir, "bin", "wnk-fleet-probe.py");
                    ProcessStartInfo psi = new ProcessStartInfo();
                    psi.FileName = _pythonExe;
                    psi.Arguments = string.Format("-B \"{0}\" --config \"{1}\"", script, _configPath);
                    psi.UseShellExecute = false;
                    psi.CreateNoWindow = true;
                    psi.RedirectStandardOutput = true;
                    psi.RedirectStandardError = true;
                    psi.StandardOutputEncoding = Encoding.UTF8;
                    psi.StandardErrorEncoding = Encoding.UTF8;

                    using (Process proc = Process.Start(psi))
                    {
                        StringBuilder outBuf = new StringBuilder();
                        StringBuilder errBuf = new StringBuilder();
                        proc.OutputDataReceived += delegate(object s, DataReceivedEventArgs ev) { if (ev.Data != null) outBuf.AppendLine(ev.Data); };
                        proc.ErrorDataReceived += delegate(object s, DataReceivedEventArgs ev) { if (ev.Data != null) errBuf.AppendLine(ev.Data); };
                        proc.BeginOutputReadLine();
                        proc.BeginErrorReadLine();
                        if (!proc.WaitForExit(15000))
                        {
                            try { proc.Kill(); } catch { }
                            errText = "probe timeout (15s)";
                        }
                        else
                        {
                            proc.WaitForExit();
                            string raw = outBuf.ToString().Trim();
                            if (!string.IsNullOrEmpty(raw))
                            {
                                parsed = ParseFleetJson(raw);
                            }
                            else
                            {
                                errText = errBuf.ToString().Trim();
                            }
                        }
                    }
                }
                catch (Exception ex)
                {
                    errText = ex.Message;
                }

                Dispatcher.BeginInvoke(new Action(delegate
                {
                    _isRefreshing = false;
                    if (parsed != null)
                    {
                        _snapshot = parsed;
                        _lastSuccess = DateTime.Now;
                        string cad = _isWindowVisible ? "30s" : "120s";
                        _lastUpdatedText = string.Format("{0:HH:mm:ss} · {1} · {2}ms", _lastSuccess, cad, parsed.ElapsedMs);
                    }
                    else
                    {
                        _lastUpdatedText = "巡检失败: " + (string.IsNullOrEmpty(errText) ? "输出不可读" : errText);
                    }
                    UpdateUI();
                }));
            });
        }

        private static string GetStr(Dictionary<string, object> d, string k, string defVal)
        {
            object v;
            return (d != null && d.TryGetValue(k, out v) && v != null) ? Convert.ToString(v) : defVal;
        }

        private static bool GetBool(Dictionary<string, object> d, string k)
        {
            object v;
            return d != null && d.TryGetValue(k, out v) && v is bool && (bool)v;
        }

        private static int GetInt(Dictionary<string, object> d, string k, int defVal)
        {
            object v;
            if (d != null && d.TryGetValue(k, out v) && v != null)
            {
                try { return Convert.ToInt32(v); } catch { }
            }
            return defVal;
        }

        private static FleetSnapshot ParseFleetJson(string raw)
        {
            int idx = raw.IndexOf('{');
            int end = raw.LastIndexOf('}');
            if (idx < 0 || end <= idx) return null;
            JavaScriptSerializer ser = new JavaScriptSerializer();
            Dictionary<string, object> root = ser.Deserialize<Dictionary<string, object>>(raw.Substring(idx, end - idx + 1));
            if (root == null) return null;

            Dictionary<string, object> sum = root.ContainsKey("summary") ? root["summary"] as Dictionary<string, object> : null;
            FleetSnapshot snap = new FleetSnapshot();
            snap.Total = GetInt(sum, "total", 0);
            snap.OkCount = GetInt(sum, "ok", 0);
            snap.Warnings = GetInt(sum, "warnings", 0);
            snap.Errors = GetInt(sum, "errors", 0);
            snap.ElapsedMs = GetInt(root, "elapsed_ms", 0);
            snap.Hosts = new List<HostStatus>();

            ArrayList list = root.ContainsKey("hosts") ? root["hosts"] as ArrayList : null;
            if (list != null)
            {
                foreach (object item in list)
                {
                    Dictionary<string, object> h = item as Dictionary<string, object>;
                    if (h == null) continue;
                    HostStatus hs = new HostStatus();
                    hs.Id = GetStr(h, "id", "host");
                    hs.Name = GetStr(h, "name", hs.Id);
                    hs.Platform = GetStr(h, "platform", "windows");
                    hs.Reachable = GetBool(h, "reachable");
                    hs.Ok = GetBool(h, "ok");
                    hs.Status = GetStr(h, "status", "error");
                    hs.Port = GetInt(h, "port", 7897);
                    hs.Listening = GetBool(h, "listening");
                    hs.ControllerOk = GetBool(h, "controller_ok");
                    hs.PinnedNow = GetStr(h, "pinned_now", "?");
                    hs.PinnedOk = GetBool(h, "pinned_ok");
                    hs.AliveNodes = GetInt(h, "alive_nodes", 0);
                    hs.FailClosedGroups = GetBool(h, "fail_closed_groups");
                    hs.RouterKind = GetStr(h, "router_kind", "none");
                    hs.RouterState = GetStr(h, "router_state", "unchecked");
                    hs.TailscaleSource = GetStr(h, "tailscale_source", "cli");
                    hs.TailscaleExit = GetBool(h, "tailscale_exit");
                    hs.RemoteBypassOk = GetBool(h, "remote_bypass_ok");
                    hs.Ipv6Off = GetBool(h, "ipv6_off");
                    hs.ExpectedCountry = GetStr(h, "expected_country", "");
                    hs.ElapsedMs = GetInt(h, "elapsed_ms", 0);
                    hs.Issues = new List<string>();
                    ArrayList iss = h.ContainsKey("issues") ? h["issues"] as ArrayList : null;
                    if (iss != null)
                    {
                        foreach (object o in iss) hs.Issues.Add(Convert.ToString(o));
                    }
                    snap.Hosts.Add(hs);
                }
            }
            return snap;
        }

        private string CompactStatusText()
        {
            if (_snapshot == null) return "巡检中…";
            if (_snapshot.Errors > 0) return string.Format("{0}/{1} 告警!", _snapshot.OkCount, _snapshot.Total);
            if (_snapshot.Warnings > 0) return string.Format("{0}/{1} 提醒", _snapshot.OkCount, _snapshot.Total);
            string cc = (_snapshot.Hosts.Count > 0) ? _snapshot.Hosts[0].ExpectedCountry : "";
            return string.IsNullOrEmpty(cc)
                ? string.Format("{0}/{1} 全绿", _snapshot.OkCount, _snapshot.Total)
                : string.Format("{0}/{1} {2}", _snapshot.OkCount, _snapshot.Total, cc);
        }

        private void UpdateUI()
        {
            string mood = CurrentMood();
            string badge = CompactStatusText();

            if (_trayIcon != null)
            {
                DrawIcon old = _trayIcon.Icon;
                _trayIcon.Icon = BuildStatusIcon(mood);
                if (old != null) old.Dispose();
                string tip = "workstation-net-kit · " + badge;
                _trayIcon.Text = tip.Length > 63 ? tip.Substring(0, 63) : tip;
            }

            DrawCurrentMascot();

            if (_isPetMode)
            {
                if (_pillDot != null) _pillDot.Fill = new SolidColorBrush(MoodWpfColor(mood));
                if (_pillText != null) _pillText.Text = badge;
                if (_bubbleBorder != null && _bubbleText != null)
                {
                    if (!string.IsNullOrEmpty(_petBubble))
                    {
                        _bubbleText.Text = _petBubble;
                        _bubbleBorder.Visibility = Visibility.Visible;
                    }
                    else
                    {
                        _bubbleBorder.Visibility = Visibility.Hidden;
                    }
                }
            }
            else
            {
                if (_cardTitle != null)
                {
                    _cardTitle.Text = (mood == "happy" ? "结界全绿 · " : (mood == "alert" ? "结界警戒 · " : "结界巡检 · ")) + badge;
                }
                if (_cardSub != null) _cardSub.Text = _lastUpdatedText;
                if (_cardBubbleBox != null && _cardBubbleText != null)
                {
                    if (!string.IsNullOrEmpty(_petBubble))
                    {
                        _cardBubbleText.Text = "🐾 " + _petBubble;
                        _cardBubbleBox.Visibility = Visibility.Visible;
                    }
                    else
                    {
                        _cardBubbleBox.Visibility = Visibility.Collapsed;
                    }
                }
                if (_hostsPanel != null)
                {
                    _hostsPanel.Children.Clear();
                    if (_snapshot == null || _snapshot.Hosts.Count == 0)
                    {
                        TextBlock loading = new TextBlock();
                        loading.Text = "正在检测本机代理与防漏门禁…";
                        loading.Foreground = new SolidColorBrush(WpfColor.FromRgb(148, 163, 184));
                        loading.FontSize = 12;
                        loading.Margin = new Thickness(4, 24, 4, 24);
                        loading.HorizontalAlignment = HorizontalAlignment.Center;
                        _hostsPanel.Children.Add(loading);
                    }
                    else
                    {
                        foreach (HostStatus h in _snapshot.Hosts)
                        {
                            _hostsPanel.Children.Add(BuildHostCard(h));
                        }
                    }
                }
            }
        }

        private Border BuildHostCard(HostStatus h)
        {
            Border card = new Border();
            card.CornerRadius = new CornerRadius(10);
            card.Padding = new Thickness(10, 8, 10, 8);
            card.Margin = new Thickness(0, 0, 0, 7);
            card.Background = new SolidColorBrush(WpfColor.FromArgb(145, 30, 41, 59));
            WpfColor bc = h.Ok ? WpfColor.FromArgb(80, 148, 163, 184) : WpfColor.FromArgb(160, 244, 63, 94);
            card.BorderBrush = new SolidColorBrush(bc);
            card.BorderThickness = new Thickness(1);

            StackPanel sp = new StackPanel();

            DockPanel top = new DockPanel();
            StackPanel left = new StackPanel();
            left.Orientation = Orientation.Horizontal;
            Ellipse dot = new Ellipse();
            dot.Width = 8;
            dot.Height = 8;
            dot.Margin = new Thickness(0, 0, 6, 0);
            dot.VerticalAlignment = VerticalAlignment.Center;
            dot.Fill = new SolidColorBrush(h.Ok ? WpfColor.FromRgb(52, 211, 153) : WpfColor.FromRgb(244, 63, 94));
            TextBlock nm = new TextBlock();
            nm.Text = h.Name;
            nm.FontSize = 12.5;
            nm.FontWeight = FontWeights.SemiBold;
            nm.Foreground = System.Windows.Media.Brushes.White;
            TextBlock os = new TextBlock();
            os.Text = " " + h.Platform;
            os.FontSize = 10;
            os.Foreground = new SolidColorBrush(WpfColor.FromRgb(148, 163, 184));
            os.VerticalAlignment = VerticalAlignment.Center;
            left.Children.Add(dot);
            left.Children.Add(nm);
            left.Children.Add(os);
            DockPanel.SetDock(left, Dock.Left);
            top.Children.Add(left);

            TextBlock right = new TextBlock();
            right.FontSize = 10.5;
            right.FontWeight = FontWeights.SemiBold;
            right.FontFamily = new System.Windows.Media.FontFamily("Consolas, Segoe UI");
            if (h.Reachable && h.ControllerOk)
            {
                right.Text = string.Format("{0} ({1})", h.PinnedNow, h.AliveNodes);
                right.Foreground = new SolidColorBrush(h.PinnedOk ? WpfColor.FromRgb(52, 211, 153) : WpfColor.FromRgb(244, 63, 94));
            }
            else
            {
                right.Text = h.Reachable ? "代理异常" : "离线";
                right.Foreground = new SolidColorBrush(WpfColor.FromRgb(244, 63, 94));
            }
            DockPanel.SetDock(right, Dock.Right);
            top.Children.Add(right);
            sp.Children.Add(top);

            WrapPanel chips = new WrapPanel();
            chips.Margin = new Thickness(0, 6, 0, 0);
            chips.Children.Add(MakeChip(string.Format(":{0} {1}", h.Port, h.Listening ? "UP" : "DOWN"), h.Listening ? WpfColor.FromRgb(52, 211, 153) : WpfColor.FromRgb(244, 63, 94)));
            chips.Children.Add(MakeChip(h.FailClosedGroups ? "防漏锁死" : "回退风险", h.FailClosedGroups ? WpfColor.FromRgb(52, 211, 153) : WpfColor.FromRgb(244, 63, 94)));
            string rLabel = (h.RouterKind == "none" && h.RouterState == "not-configured") ? "系统代理" : string.Format("{0}: {1}", h.RouterKind, h.RouterState);
            WpfColor rCol = (h.RouterState == "active") ? WpfColor.FromRgb(52, 211, 153) : ((h.RouterState == "not-configured") ? WpfColor.FromRgb(148, 163, 184) : WpfColor.FromRgb(245, 158, 11));
            chips.Children.Add(MakeChip(rLabel, rCol));
            sp.Children.Add(chips);

            TextBlock meta = new TextBlock();
            meta.Margin = new Thickness(0, 5, 0, 0);
            meta.FontSize = 10;
            meta.FontFamily = new System.Windows.Media.FontFamily("Consolas, Segoe UI");
            meta.Foreground = new SolidColorBrush(WpfColor.FromRgb(148, 163, 184));
            meta.Text = string.Format("TS {0}  ·  远控直连 {1}  ·  IPv6 {2}  ·  {3}ms",
                h.TailscaleExit ? "EXIT!" : h.TailscaleSource,
                h.RemoteBypassOk ? "✓" : "✗",
                h.Ipv6Off ? "关" : "开",
                h.ElapsedMs);
            sp.Children.Add(meta);

            if (h.Issues != null && h.Issues.Count > 0)
            {
                for (int i = 0; i < Math.Min(3, h.Issues.Count); i++)
                {
                    TextBlock iss = new TextBlock();
                    iss.Text = "• " + h.Issues[i];
                    iss.FontSize = 10.5;
                    iss.Foreground = new SolidColorBrush(WpfColor.FromRgb(251, 191, 36));
                    iss.TextWrapping = TextWrapping.Wrap;
                    iss.Margin = new Thickness(0, 3, 0, 0);
                    sp.Children.Add(iss);
                }
            }

            card.Child = sp;
            return card;
        }

        private static Border MakeChip(string text, WpfColor col)
        {
            Border b = new Border();
            b.CornerRadius = new CornerRadius(8);
            b.Padding = new Thickness(6, 2, 6, 2);
            b.Margin = new Thickness(0, 0, 5, 3);
            b.Background = new SolidColorBrush(WpfColor.FromArgb(40, col.R, col.G, col.B));
            TextBlock tb = new TextBlock();
            tb.Text = text;
            tb.FontSize = 10;
            tb.FontWeight = FontWeights.SemiBold;
            tb.Foreground = new SolidColorBrush(col);
            b.Child = tb;
            return b;
        }
    }

    public static class Program
    {
        private static string FindPython(string configured)
        {
            if (!string.IsNullOrEmpty(configured) && File.Exists(configured) && configured.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) < 0)
            {
                return configured;
            }
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            string[] dirs = pathEnv.Split(';');
            string[] names = new string[] { "python.exe", "python3.exe" };
            for (int n = 0; n < names.Length; n++)
            {
                for (int i = 0; i < dirs.Length; i++)
                {
                    string d = dirs[i].Trim();
                    if (string.IsNullOrEmpty(d) || d.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) >= 0) continue;
                    string cand = System.IO.Path.Combine(d, names[n]);
                    if (File.Exists(cand)) return cand;
                }
            }
            return "python.exe";
        }

        private static string ResolveRepoDir(string configured)
        {
            string envRepo = Environment.GetEnvironmentVariable("WNK_REPO_DIR");
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            string[] cands = new string[]
            {
                envRepo,
                configured,
                System.IO.Path.Combine(home, "workstation-net-kit"),
                System.IO.Path.Combine(home, "projects", "workstation-net-kit")
            };
            for (int i = 0; i < cands.Length; i++)
            {
                string c = cands[i];
                if (!string.IsNullOrEmpty(c) && File.Exists(System.IO.Path.Combine(c, "bin", "wnk-fleet-probe.py")))
                {
                    return c;
                }
            }
            return System.IO.Path.Combine(home, "workstation-net-kit");
        }

        [STAThread]
        public static void Main(string[] args)
        {
            bool createdNew;
            using (Mutex mutex = new Mutex(true, "Local\\WorkstationNetKit_WardWidget_SingleInstance", out createdNew))
            {
                if (!createdNew)
                {
                    // Strict single-instance guard: never spawn duplicate tray icons or desktop pets.
                    return;
                }

                string exeDir = AppDomain.CurrentDomain.BaseDirectory;
                string cfgRepo = null;
                string cfgPy = null;
                try
                {
                    string cfgFile = System.IO.Path.Combine(exeDir, "ward-widget.config.json");
                    if (File.Exists(cfgFile))
                    {
                        JavaScriptSerializer ser = new JavaScriptSerializer();
                        Dictionary<string, object> obj = ser.Deserialize<Dictionary<string, object>>(File.ReadAllText(cfgFile, Encoding.UTF8));
                        if (obj != null)
                        {
                            if (obj.ContainsKey("repo_dir") && obj["repo_dir"] != null) cfgRepo = Convert.ToString(obj["repo_dir"]);
                            if (obj.ContainsKey("python_exe") && obj["python_exe"] != null) cfgPy = Convert.ToString(obj["python_exe"]);
                        }
                    }
                }
                catch { }

                string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
                string repoDir = ResolveRepoDir(cfgRepo);
                string pythonExe = FindPython(cfgPy);
                string machineCfg = Environment.GetEnvironmentVariable("WNK_CONFIG");
                if (string.IsNullOrEmpty(machineCfg))
                {
                    machineCfg = System.IO.Path.Combine(home, ".config", "workstation-net-kit", "machine.json");
                }
                string prefsPath = System.IO.Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "workstation-net-kit",
                    "ward-widget-prefs.json"
                );

                Application app = new Application();
                app.ShutdownMode = ShutdownMode.OnMainWindowClose;
                WardWindow win = new WardWindow(repoDir, pythonExe, machineCfg, prefsPath);
                app.Run(win);
            }
        }
    }
}
