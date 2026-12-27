import os, sys, time, ctypes, subprocess, threading, urllib.request, http.server, socketserver
import tkinter as tk
from tkinter import messagebox, scrolledtext

APP_TITLE = "LM Hub Bridge v4"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
PUBLIC_PORT = 1234      # EasyTier / Phone connects here
INTERNAL_PORT = 1235    # LM Studio runs here on-demand
IDLE_SHUTDOWN_SEC = 600 # 10 minutes idle -> stop LM Studio server

last_activity = 0.0
proxy_state = {"clients": 0, "lm_up": False, "last_err": "", "et_started_at": 0.0}
wake_lock = threading.Lock()

def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False

def exe_path():
    return sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__)

def desktop_lnk():
    return os.path.join(os.environ.get("USERPROFILE", "."), "Desktop", "LM Hub Bridge.lnk")

def find_file(candidates):
    for p in candidates:
        p = os.path.expandvars(p)
        if os.path.exists(p):
            return p
    return None

def find_easytier_exe():
    return find_file([
        r"%LOCALAPPDATA%\easytier-gui\easytier-gui.exe",
        r"%LOCALAPPDATA%\Programs\easytier-gui\easytier-gui.exe",
        r"%ProgramFiles%\easytier-gui\easytier-gui.exe",
        r"%ProgramFiles(x86)%\easytier-gui\easytier-gui.exe",
        r"%USERPROFILE%\Desktop\easytier-gui.lnk",
        r"%USERPROFILE%\Downloads\easytier-gui.exe",
    ])

def proc_running(substr):
    try:
        r = subprocess.run(["tasklist"], capture_output=True, text=True, timeout=4, creationflags=CREATE_NO_WINDOW)
        return substr.lower() in r.stdout.lower()
    except Exception:
        return False

def get_easytier_ip():
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object {$_.IPAddress -like '10.126.*'} | Select-Object -First 1).IPAddress"],
            capture_output=True, text=True, timeout=5, creationflags=CREATE_NO_WINDOW
        )
        return r.stdout.strip()
    except Exception:
        return ""

def ensure_easytier_running(visible=False):
    if proc_running("easytier"):
        if visible:
            et_exe = find_easytier_exe()
            if et_exe:
                try:
                    subprocess.run(["taskkill", "/F", "/IM", "easytier-gui.exe"], capture_output=True, timeout=4, creationflags=CREATE_NO_WINDOW)
                except Exception:
                    pass
                subprocess.Popen([et_exe])
        return True
    et_exe = find_easytier_exe()
    if not et_exe:
        proxy_state["last_err"] = "easytier-gui.exe bulunamadı."
        return False
    try:
        if visible:
            subprocess.Popen([et_exe])
        else:
            subprocess.Popen(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
                 f"Start-Process -FilePath '{et_exe}' -WindowStyle Hidden"],
                creationflags=CREATE_NO_WINDOW
            )
        proxy_state["et_started_at"] = time.time()
        return True
    except Exception as e:
        proxy_state["last_err"] = f"EasyTier açılamadı: {e}"
        return False

def find_lms():
    return find_file([
        r"%USERPROFILE%\.lmstudio\bin\lms.exe",
        r"%LOCALAPPDATA%\Programs\LM Studio\resources\app\.webpack\lms.exe",
    ])

def check_internal_lm():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{INTERNAL_PORT}/v1/models", timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False

def ensure_lm_awake():
    global last_activity
    last_activity = time.time()
    if check_internal_lm():
        proxy_state["lm_up"] = True
        return True
    with wake_lock:
        if check_internal_lm():
            proxy_state["lm_up"] = True
            return True
        lms = find_lms()
        if not lms:
            proxy_state["last_err"] = "lms.exe bulunamadı."
            return False
        try:
            subprocess.run(
                [lms, "server", "start", "--bind", "127.0.0.1", "--cors", "--port", str(INTERNAL_PORT)],
                capture_output=True, text=True, timeout=15, creationflags=CREATE_NO_WINDOW
            )
            for _ in range(15):
                if check_internal_lm():
                    proxy_state["lm_up"] = True
                    return True
                time.sleep(0.6)
        except Exception as e:
            proxy_state["last_err"] = f"lms başlatma hatası: {e}"
    return False

def stop_lm_server():
    lms = find_lms()
    if not lms:
        return
    try:
        subprocess.run([lms, "server", "stop"], capture_output=True, text=True, timeout=8, creationflags=CREATE_NO_WINDOW)
        proxy_state["lm_up"] = False
    except Exception:
        pass

def ensure_firewall(port=PUBLIC_PORT):
    try:
        cmd = (
            f"if (!(Get-NetFirewallRule -DisplayName 'LMStudio-{port}' -ErrorAction SilentlyContinue)) "
            f"{{ New-NetFirewallRule -DisplayName 'LMStudio-{port}' -Direction Inbound -Protocol TCP -LocalPort {port} -Action Allow }}"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                       capture_output=True, text=True, timeout=6, creationflags=CREATE_NO_WINDOW)
        return True
    except Exception:
        return False

def is_autostart_on():
    try:
        r = subprocess.run(["schtasks", "/Query", "/TN", "LMHubBridge"],
                           capture_output=True, text=True, timeout=4, creationflags=CREATE_NO_WINDOW)
        return r.returncode == 0
    except Exception:
        return False

def set_autostart(enable):
    if enable:
        cmd = ["schtasks", "/Create", "/TN", "LMHubBridge", "/TR", f'"{exe_path()}"', "/SC", "ONLOGON", "/RL", "HIGHEST", "/F"]
    else:
        cmd = ["schtasks", "/Delete", "/TN", "LMHubBridge", "/F"]
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
    ok = (r.returncode == 0)
    if ok and is_shortcut_on():
        set_shortcut(True)
    return ok, (r.stdout + r.stderr).strip()

def is_shortcut_on():
    return os.path.exists(desktop_lnk())

def set_shortcut(enable):
    desk = desktop_lnk()
    if not enable:
        try:
            if os.path.exists(desk):
                os.remove(desk)
            return True, "Kaldırıldı"
        except Exception as e:
            return False, str(e)
    exe = exe_path()
    # Use schtasks launcher when autostart task exists so clicking opens with zero UAC popup
    if is_autostart_on():
        target = "schtasks.exe"
        args = '/run /tn "LMHubBridge"'
    else:
        target = exe
        args = ""
    ps = (
        "$ws=New-Object -ComObject WScript.Shell;"
        + f"$lnk=$ws.CreateShortcut('{desk}');"
        + f"$lnk.TargetPath='{target}';"
        + f"$lnk.Arguments='{args}';"
        + f"$lnk.WorkingDirectory='{os.path.dirname(exe)}';"
        + f"$lnk.IconLocation='{exe},0';"
        + "$lnk.Save()"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
    return r.returncode == 0, (r.stdout + r.stderr).strip()

class ProxyHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _forward(self):
        global last_activity
        last_activity = time.time()
        proxy_state["clients"] += 1
        try:
            if not ensure_lm_awake():
                self.send_response(503)
                self._cors()
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":"LM Studio server uyandirilamadi"}')
                return

            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(length) if length > 0 else None
            target = f"http://127.0.0.1:{INTERNAL_PORT}{self.path}"
            req = urllib.request.Request(target, data=body, method=self.command)
            for k, v in self.headers.items():
                if k.lower() not in ("host", "content-length", "connection"):
                    req.add_header(k, v)
            with urllib.request.urlopen(req, timeout=300) as resp:
                self.send_response(resp.status)
                self._cors()
                ct = resp.headers.get("Content-Type", "application/json")
                self.send_header("Content-Type", ct)
                self.end_headers()
                while True:
                    chunk = resp.read(1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    last_activity = time.time()
        except Exception as e:
            proxy_state["last_err"] = str(e)
            try:
                self.send_response(502)
                self._cors()
                self.end_headers()
                self.wfile.write(str(e).encode("utf-8", errors="ignore"))
            except Exception:
                pass
        finally:
            proxy_state["clients"] = max(0, proxy_state["clients"] - 1)

    def do_GET(self):
        self._forward()

    def do_POST(self):
        self._forward()

class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

def start_proxy_thread():
    def run():
        try:
            srv = ThreadedServer(("0.0.0.0", PUBLIC_PORT), ProxyHandler)
            srv.serve_forever()
        except Exception as e:
            proxy_state["last_err"] = f"Proxy 1234 açılamadı: {e}"
    threading.Thread(target=run, daemon=True).start()

def watchdog_loop():
    while True:
        try:
            ensure_easytier_running(visible=False)
            proxy_state["lm_up"] = check_internal_lm()
            if proxy_state["lm_up"] and proxy_state["clients"] == 0 and last_activity > 0:
                if time.time() - last_activity > IDLE_SHUTDOWN_SEC:
                    stop_lm_server()
        except Exception as e:
            proxy_state["last_err"] = str(e)
        time.sleep(15)

RAW_COMMANDS = """=== LM HUB BRIDGE v4 - HAM KOMUTLAR ===

[1] Firewall kuralı (Yönetici PowerShell):
New-NetFirewallRule -DisplayName "LMStudio-1234" -Direction Inbound -Protocol TCP -LocalPort 1234 -Action Allow

[2] Dahili LM Studio sunucusunu elle başlat (1235):
%USERPROFILE%\\.lmstudio\\bin\\lms.exe server start --bind 127.0.0.1 --cors --port 1235

[3] Köprü portunu test et (1234):
Invoke-RestMethod http://127.0.0.1:1234/v1/models

[4] EasyTier IP kontrol:
Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -like "10.126.*" }

[5] Açılışta yönetici başlat (Task Scheduler):
schtasks /Create /TN "LMHubBridge" /TR "<EXE_YOLU>" /SC ONLOGON /RL HIGHEST /F
"""

class App:
    def __init__(self, root):
        self.root = root
        root.title(APP_TITLE)
        root.geometry("430x290")
        root.resizable(False, False)
        root.configure(bg="#0d1117")
        try:
            ico = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(__file__)), "app.ico")
            if os.path.exists(ico):
                root.iconbitmap(ico)
        except Exception:
            pass

        if is_admin():
            ensure_firewall(PUBLIC_PORT)
        start_proxy_thread()
        threading.Thread(target=watchdog_loop, daemon=True).start()

        self.last_diag = ""
        self.var_auto = tk.BooleanVar(value=is_autostart_on())
        self.var_lnk = tk.BooleanVar(value=is_shortcut_on())

        # Clean top status banner + small gear button
        self.banner = tk.Frame(root, bg="#ca8a04", height=84)
        self.banner.pack(fill="x", padx=14, pady=(14, 10))
        self.banner.pack_propagate(False)

        top_row = tk.Frame(self.banner, bg="#ca8a04")
        top_row.pack(fill="x", padx=12, pady=(12, 2))
        self.top_row = top_row

        self.lbl_title = tk.Label(top_row, text="HAZIRLANIYOR...", bg="#ca8a04", fg="#fff", font=("Segoe UI", 13, "bold"))
        self.lbl_title.pack(side="left")

        self.gear_btn = tk.Button(
            top_row, text="⚙", bg="#1f2937", fg="#fff", relief="flat",
            font=("Segoe UI", 12), width=3, cursor="hand2", command=self.open_settings
        )
        self.gear_btn.pack(side="right")

        self.lbl_sub = tk.Label(self.banner, text="EasyTier + Akıllı Köprü (1234→1235)", bg="#ca8a04", fg="#f3f4f6", font=("Segoe UI", 9))
        self.lbl_sub.pack(anchor="w", padx=12)

        self.info = tk.Label(root, text="", bg="#161b22", fg="#e6edf3", font=("Consolas", 9),
                             justify="left", anchor="nw", padx=10, pady=10, relief="solid", bd=1)
        self.info.pack(fill="x", padx=14, pady=(0, 12), ipady=8)

        # Only 2 buttons on main screen
        row1 = tk.Frame(root, bg="#0d1117")
        row1.pack(fill="x", padx=14, pady=(0, 8))
        tk.Button(row1, text="Kontrol / Yenile", bg="#2563eb", fg="#fff", relief="flat",
                  font=("Segoe UI", 9, "bold"), command=self.refresh).pack(side="left", expand=True, fill="x", padx=(0, 4), ipady=8)
        tk.Button(row1, text="LM Uyut", bg="#374151", fg="#fff", relief="flat",
                  font=("Segoe UI", 9), command=self.manual_sleep).pack(side="left", expand=True, fill="x", padx=(4, 0), ipady=8)

        adm = "Yönetici: EVET (UAC aktif)" if is_admin() else "Yönetici: HAYIR"
        tk.Label(root, text=adm, bg="#0d1117", fg="#8b949e", font=("Segoe UI", 8)).pack(pady=(2, 0))

        self.refresh()
        self.root.after(5000, self.auto_tick)

    def auto_tick(self):
        self.refresh()
        self.root.after(5000, self.auto_tick)

    def set_state(self, color, title, sub, details, copy_err=False):
        cmap = {"green": "#16a34a", "yellow": "#ca8a04", "red": "#dc2626"}
        bg = cmap.get(color, "#ca8a04")
        self.banner.configure(bg=bg)
        self.top_row.configure(bg=bg)
        self.lbl_title.configure(bg=bg, text=title)
        self.lbl_sub.configure(bg=bg, text=sub)
        self.info.configure(text=details)
        self.last_diag = details
        if copy_err and details:
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(details)
                self.root.update()
            except Exception:
                pass

    def refresh(self):
        ip = get_easytier_ip()
        et_ok = bool(ip)
        et_proc = proc_running("easytier")
        lm_txt = "AÇIK (istek bekliyor)" if proxy_state["lm_up"] else "UYKUDA (telefondan istek gelince açılır)"
        err = proxy_state["last_err"]
        if err and not et_ok:
            self.set_state("red", "HATA (Panoya Kopyalandı)", "Detay için ⚙ Ayarlar'a bak.", err, False)
        elif et_ok:
            proxy_state["last_err"] = ""
            self.set_state("green", "KÖPRÜ HAZIR", "İstek gelince LM Studio otomatik açılır.",
                           f"EasyTier IP : {ip}\nKöprü Port  : {PUBLIC_PORT} → {INTERNAL_PORT}\nLM Studio   : {lm_txt}", False)
        elif et_proc:
            self.set_state("yellow", "AĞ BAŞLATILMAMIŞ", "⚙ → EasyTier Aç → Run Network'e bas.",
                           f"EasyTier    : Açık (IP yok)\nLM Studio   : {lm_txt}", False)
        else:
            self.set_state("yellow", "EASYTIER BEKLENİYOR", "Arka planda başlatılıyor...",
                           f"EasyTier IP : bekleniyor\nLM Studio   : {lm_txt}", False)

    def manual_sleep(self):
        threading.Thread(target=stop_lm_server, daemon=True).start()
        self.refresh()

    def toggle_auto(self):
        want = self.var_auto.get()
        ok, msg = set_autostart(want)
        if not ok:
            self.var_auto.set(not want)
            proxy_state["last_err"] = msg
            self.set_state("red", "HATA (Panoya Kopyalandı)", "Yönetici izni gerekiyor.", msg, True)

    def toggle_lnk(self):
        want = self.var_lnk.get()
        ok, msg = set_shortcut(want)
        if not ok:
            self.var_lnk.set(not want)
            proxy_state["last_err"] = msg
            self.set_state("red", "HATA (Panoya Kopyalandı)", "Kısayol güncellenemedi.", msg, True)

    def open_settings(self):
        s = tk.Toplevel(self.root)
        s.title("Ayarlar, Kodlar ve Hata Logu")
        s.geometry("500x480")
        s.configure(bg="#0d1117")

        tframe = tk.Frame(s, bg="#161b22", relief="solid", bd=1)
        tframe.pack(fill="x", padx=12, pady=(12, 8))

        self.var_auto.set(is_autostart_on())
        self.var_lnk.set(is_shortcut_on())

        tk.Checkbutton(
            tframe, text="Açılışta yönetici olarak başlat (UAC sormaz)", variable=self.var_auto,
            bg="#161b22", fg="#e6edf3", selectcolor="#0d1117", activebackground="#161b22",
            activeforeground="#fff", font=("Segoe UI", 9, "bold"), command=self.toggle_auto
        ).pack(anchor="w", padx=10, pady=(7, 2))

        tk.Checkbutton(
            tframe, text="Masaüstü kısayolu oluştur (UAC sormaz)", variable=self.var_lnk,
            bg="#161b22", fg="#e6edf3", selectcolor="#0d1117", activebackground="#161b22",
            activeforeground="#fff", font=("Segoe UI", 9, "bold"), command=self.toggle_lnk
        ).pack(anchor="w", padx=10, pady=(2, 7))

        brow = tk.Frame(s, bg="#0d1117")
        brow.pack(fill="x", padx=12, pady=(0, 8))
        tk.Button(brow, text="EasyTier Aç", bg="#ca8a04", fg="#fff", relief="flat",
                  font=("Segoe UI", 9, "bold"),
                  command=lambda: threading.Thread(target=lambda: ensure_easytier_running(visible=True), daemon=True).start()
                  ).pack(side="left", expand=True, fill="x", padx=(0, 4), ipady=6)
        tk.Button(brow, text="Kurulum Sihirbazı", bg="#1f2937", fg="#e5e7eb", relief="flat",
                  font=("Segoe UI", 9), command=self.open_wizard
                  ).pack(side="left", expand=True, fill="x", padx=(4, 0), ipady=6)

        tk.Label(s, text="Ham Kodlar & Son Hata / Durum", bg="#0d1117", fg="#9ca3af", font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=12, pady=(2, 3))
        err_txt = proxy_state["last_err"] or "Hata yok."
        text = (
            "--- SON HATA ---\n" + err_txt +
            "\n\n--- SON DURUM ---\n" + self.last_diag +
            "\n\n" + RAW_COMMANDS.replace("<EXE_YOLU>", exe_path())
        )
        box = scrolledtext.ScrolledText(s, bg="#161b22", fg="#e6edf3", insertbackground="#fff", font=("Consolas", 8.5), wrap="word")
        box.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        box.insert("1.0", text)

        def copy_all():
            self.root.clipboard_clear()
            self.root.clipboard_append(box.get("1.0", "end-1c"))
            self.root.update()
            messagebox.showinfo(APP_TITLE, "Tüm kodlar ve log panoya kopyalandı!")
        tk.Button(s, text="Hepsini Kopyala", bg="#2563eb", fg="#fff", relief="flat",
                  font=("Segoe UI", 9, "bold"), command=copy_all).pack(fill="x", padx=12, pady=(0, 12), ipady=6)

    def open_wizard(self):
        w = tk.Toplevel(self.root)
        w.title("LM Hub Kurulum Sihirbazı")
        w.geometry("360x220")
        w.resizable(False, False)
        w.configure(bg="#0d1117")
        tk.Label(w, text="Hızlı Kurulum", bg="#0d1117", fg="#fff", font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=16, pady=(14, 6))
        v1 = tk.BooleanVar(value=True)
        v2 = tk.BooleanVar(value=True)
        v3 = tk.BooleanVar(value=True)
        tk.Checkbutton(w, text="Açılışta yönetici olarak başlat", variable=v2, bg="#0d1117", fg="#e6edf3", selectcolor="#161b22").pack(anchor="w", padx=16, pady=2)
        tk.Checkbutton(w, text="Masaüstü kısayolu oluştur (UAC sormaz)", variable=v1, bg="#0d1117", fg="#e6edf3", selectcolor="#161b22").pack(anchor="w", padx=16, pady=2)
        tk.Checkbutton(w, text="TCP 1234 Firewall kuralını aç", variable=v3, bg="#0d1117", fg="#e6edf3", selectcolor="#161b22").pack(anchor="w", padx=16, pady=2)
        def apply():
            errs = []
            if v2.get():
                ok, m = set_autostart(True)
                if not ok: errs.append(m)
            if v1.get():
                ok, m = set_shortcut(True)
                if not ok: errs.append(m)
            if v3.get() and is_admin():
                ensure_firewall(PUBLIC_PORT)
            self.var_lnk.set(is_shortcut_on())
            self.var_auto.set(is_autostart_on())
            if errs:
                proxy_state["last_err"] = "\n".join(errs)
                self.set_state("red", "HATA (Panoya Kopyalandı)", "Kurulum hatası.", "\n".join(errs), True)
            else:
                messagebox.showinfo(APP_TITLE, "Kurulum tamamlandı!")
            w.destroy()
            self.refresh()
        tk.Button(w, text="Uygula ve Bitir", bg="#16a34a", fg="#fff", relief="flat", font=("Segoe UI", 9, "bold"), command=apply).pack(fill="x", padx=16, pady=14, ipady=6)

if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
