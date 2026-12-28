// Поддельные Illustrator, Photoshop и 1С: настоящие окна Windows с меню, кнопками, полями и холстом.
// Роль выбирается по имени файла. Illustrator и Photoshop отвечают на скрипты через COM, как настоящие
// (сам скрипт выполняет node на подделке документа из fake_dom.js). hang: программа, которая зависла.
using System;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[ComVisible(true), Guid("6f1c0f0a-3d1e-4f6e-9a53-7a1f0c5e2b11"), ClassInterface(ClassInterfaceType.AutoDual)]
public class FakeApp
{
    public string DoJavaScript(string code) { return Fake.Eval(code); }
}

class Canvas : Panel
{
    public RectangleF Sheet;
    public Canvas() { DoubleBuffered = true; }
    protected override void OnPaint(PaintEventArgs e)
    {
        e.Graphics.Clear(Color.FromArgb(83, 83, 83));
        var r = Rectangle.Round(Sheet);
        e.Graphics.FillRectangle(Brushes.White, r);
        e.Graphics.FillEllipse(Brushes.IndianRed, r.X + 60, r.Y + 60, 180, 120);
        using (var big = new Font("Segoe UI", 20)) { e.Graphics.DrawString("DRAWING WORDS", big, Brushes.Black, r.X + 40, r.Y + 220); }
    }
}

static class Fake
{
    [DllImport("oleaut32.dll")]
    static extern int RegisterActiveObject([MarshalAs(UnmanagedType.IUnknown)] object o, ref Guid id, uint flags, out uint cookie);
    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    static string role;
    static Canvas canvas;

    static string N(double v) { return v.ToString("0.####", CultureInfo.InvariantCulture); }

    public static string Eval(string code)
    {
        Point p = canvas.PointToScreen(Point.Empty);
        double k = 0.9, left = -canvas.Sheet.X / k, top = 400 + canvas.Sheet.Y / k;
        string view = role == "illustrator"
            ? "[" + N(left) + "," + N(top) + "," + N(left + canvas.Width / k) + "," + N(top - canvas.Height / k) + "]"
            : "[" + p.X + "," + p.Y + "," + N(canvas.Sheet.X) + "," + N(canvas.Sheet.Y) + "]";
        var s = new ProcessStartInfo("node", "fake_dom.js " + role + " " + view) {
            UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true, CreateNoWindow = true,
            WorkingDirectory = AppDomain.CurrentDomain.BaseDirectory, StandardOutputEncoding = Encoding.UTF8 };
        var node = Process.Start(s);
        byte[] data = new UTF8Encoding(false).GetBytes(code);
        node.StandardInput.BaseStream.Write(data, 0, data.Length);
        node.StandardInput.Close();
        string answer = node.StandardOutput.ReadToEnd().Trim();
        node.WaitForExit();
        return answer;
    }

    static T Put<T>(Form f, T c, int x, int y, int w, int h, string text) where T : Control
    {
        c.SetBounds(x, y, w, h);
        c.Text = text;
        f.Controls.Add(c);
        return c;
    }

    [STAThread]
    static void Main()
    {
        SetProcessDPIAware();
        role = Path.GetFileNameWithoutExtension(Application.ExecutablePath).ToLowerInvariant();
        if (role == "toast") {
            var note = new Form { TopMost = true, StartPosition = FormStartPosition.Manual, Location = new Point(760, 330), ClientSize = new Size(190, 60),
                                  FormBorderStyle = FormBorderStyle.None, BackColor = Color.White, Font = new Font("Segoe UI", 12), ShowInTaskbar = false };
            Put(note, new Label(), 8, 16, 180, 30, "SECRET MESSAGE");
            Application.Run(note);
            return;
        }
        var f = new Form { Text = role == "1cv8c" ? "Петрова Анна Ивановна / Зарплата ООО \"Ромашка\"" : "Кот.ai @ 90 %",
                           StartPosition = FormStartPosition.Manual, Location = new Point(10, 10), ClientSize = new Size(960, 640),
                           Font = new Font("Segoe UI", 9) };
        if (role == "1cv8c") {
            Put(f, new Button(), 10, 10, 160, 28, "Провести и закрыть");
            Put(f, new Button(), 180, 10, 100, 28, "Записать");
            Put(f, new Button(), 700, 10, 220, 28, "Петрова Анна Ивановна");
            Put(f, new CheckBox(), 300, 10, 200, 28, "Не показывать");
            Put(f, new Label(), 10, 60, 100, 24, "Сотрудник:");
            Put(f, new TextBox(), 120, 60, 300, 24, "Иванова Мария Петровна");
            Put(f, new Label(), 10, 90, 100, 24, "Оклад:");
            Put(f, new TextBox(), 120, 90, 300, 24, "45 200,00");
            var g = Put(f, new DataGridView { AllowUserToAddRows = false }, 10, 130, 900, 300, "");
            g.Columns.Add("a", "Сотрудник"); g.Columns.Add("b", "Сумма");
            for (int i = 0; i < 6; i++) { g.Rows.Add("Сидоренко Пётр Иванович", (45200 + i * 100).ToString("N2")); }
            var t = Put(f, new TabControl(), 10, 450, 900, 120, "");
            t.TabPages.Add("Начисление 0012 от 31.10.2026, Петрова А. И.");
        } else {
            canvas = new Canvas { Sheet = new RectangleF(100.4f, 60.7f, 540, 360) };
            Put(f, canvas, 60, 40, 660, 560, "");
            Put(f, new Button(), 740, 40, 200, 28, "Слои");
            Put(f, new Button(), 740, 76, 200, 28, "Обводка");
            Put(f, new Label(), 740, 120, 200, 24, "Непрозрачность");
            Put(f, new Label(), 740, 150, 200, 24, "Properties Stroke Opacity");
            var tool = Put(f, new Button(), 10, 40, 36, 36, "");
            tool.AccessibleName = "";
            var m = new MainMenu();
            var file = m.MenuItems.Add("&Файл");
            file.MenuItems.Add(new MenuItem("&Новый...", (o, e) => { }, Shortcut.CtrlN));
            file.MenuItems.Add(new MenuItem("&Сохранить", (o, e) => { }, Shortcut.CtrlS));
            var more = file.MenuItems.Add("Экспорт");
            more.MenuItems.Add("Экспортировать как...");
            m.MenuItems.Add("&Правка").MenuItems.Add(new MenuItem("Отменить", (o, e) => { }, Shortcut.CtrlZ));
            f.Menu = m;
            if (role == "illustrator" || role == "photoshop") {
                uint cookie;
                var id = new Guid(role == "illustrator" ? "11111111-aaaa-4bbb-8ccc-000000000001" : "11111111-aaaa-4bbb-8ccc-000000000002");
                int hr = RegisterActiveObject(new FakeApp(), ref id, 0, out cookie);
                Console.WriteLine(role + " RegisterActiveObject 0x" + hr.ToString("X8"));
            }
        }
        if (role == "hang") {
            var timer = new System.Windows.Forms.Timer { Interval = 1500, Enabled = true };
            timer.Tick += (o, e) => Thread.Sleep(Timeout.Infinite);
        }
        Application.Run(f);
    }
}
