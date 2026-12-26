import os, sys, json, ctypes, subprocess, threading, urllib.request
import tkinter as tk
from tkinter import messagebox, scrolledtext

APP_TITLE = "LM Hub Bridge"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
PORT = 1234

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
             "(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object {$_.IPAddress -like '10.126.126.*'} | Select-Object -First 1).IPAddress"],
            capture_output=True, text=True, timeout=5, creationflags=CREATE_NO_WINDOW
        )
        return r.stdout.strip()
    except Exception:
        return ""

def check_lmstudio(port=PORT):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/models", timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False

def start_lmstudio_server(port=PORT):
    lms = find_file([
        r"%USERPROFILE%\.lmstudio\bin\lms.exe",
        r"%LOCALAPPDATA%\Programs\LM Studio\resources\app\.webpack\lms.exe",
    ])
    if not lms:
        return False, "lms.exe bulunamadı"
    try:
        r = subprocess.run(
            [lms, "server", "start", "--cors", "--port", str(port)],
            capture_output=True, text=True, timeout=10, creationflags=CREATE_NO_WINDOW
        )
        return r.returncode == 0, (r.stdout + r.stderr).strip()
    except Exception as e:
        return False, str(e)

def ensure_firewall(port=PORT):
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
    return r.returncode == 0, (r.stdout + r.stderr).strip()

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
    ps = (
        "$ws=New-Object -ComObject WScript.Shell;"
        + f"$lnk=$ws.CreateShortcut('{desk}');"
        + f"$lnk.TargetPath='{exe}';"
        + f"$lnk.IconLocation='{exe},0';"
        + "$lnk.Save()"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
    return r.returncode == 0, (r.stdout + r.stderr).strip()

RAW_COMMANDS = """=== LM HUB BRIDGE - HAM KOMUTLAR & DURUM ===

[1] Firewall kuralını aç (TCP 1234 - Yönetici PowerShell):
New-NetFirewallRule -DisplayName "LMStudio-1234" -Direction Inbound -Protocol TCP -LocalPort 1234 -Action Allow

[2] LM Studio Local Server'ı CORS ile başlat:
%USERPROFILE%\\.lmstudio\\bin\\lms.exe server start --cors --port 1234

[3] LM Studio API test (yerel):
Invoke-RestMethod http://127.0.0.1:1234/v1/models

[4] EasyTier IP kontrol:
Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -like "10.126.126.*" }

[5] Açılışta yönetici başlat (Task Scheduler):
schtasks /Create /TN "LMHubBridge" /TR "<EXE_YOLU>" /SC ONLOGON /RL HIGHEST /F

[6] Telefon (LM Chat) bağlantı bilgileri:
API URL (gömülü tünel): http://127.0.0.1:1234/v1
API URL (direkt)      : http://10.126.126.171:1234/v1
Giriş Düğümleri       : tcp://easytier.weiai.org.cn:11010,tcp://225284.xyz:11010
"""

class App:
    def __init__(self, root):
        self.root = root
        root.title(APP_TITLE)
        root.geometry("420x395")
        root.resizable(False, False)
        root.configure(bg="#0d1117")
        try:
            ico = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(__file__)), "app.ico")
            if os.path.exists(ico):
                root.iconbitmap(ico)
        except Exception:
            pass

        self.last_diag = ""
        self.banner = tk.Frame(root, bg="#ca8a04", height=84)
        self.banner.pack(fill="x", padx=14, pady=(14, 10))
        self.banner.pack_propagate(False)

        self.lbl_title = tk.Label(self.banner, text="BAŞLATILIYOR...", bg="#ca8a04", fg="#fff", font=("Segoe UI", 13, "bold"))
        self.lbl_title.pack(anchor="w", padx=12, pady=(14, 2))
        self.lbl_sub = tk.Label(self.banner, text="EasyTier ve LM Studio hazırlanıyor", bg="#ca8a04", fg="#f3f4f6", font=("Segoe UI", 9))
        self.lbl_sub.pack(anchor="w", padx=12)

        self.info = tk.Label(root, text="", bg="#161b22", fg="#e6edf3", font=("Consolas", 9),
                             justify="left", anchor="nw", padx=10, pady=10, relief="solid", bd=1)
        self.info.pack(fill="x", padx=14, pady=(0, 10), ipady=10)

        # Toggle ticks row
        tframe = tk.Frame(root, bg="#161b22", relief="solid", bd=1)
        tframe.pack(fill="x", padx=14, pady=(0, 10))

        self.var_auto = tk.BooleanVar(value=is_autostart_on())
        self.var_lnk = tk.BooleanVar(value=is_shortcut_on())

        tk.Checkbutton(
            tframe, text="Açılışta yönetici olarak başlat", variable=self.var_auto,
            bg="#161b22", fg="#e6edf3", selectcolor="#0d1117", activebackground="#161b22",
            activeforeground="#fff", font=("Segoe UI", 9, "bold"), command=self.toggle_auto
        ).pack(anchor="w", padx=10, pady=(7, 2))

        tk.Checkbutton(
            tframe, text="Masaüstü kısayolu oluştur", variable=self.var_lnk,
            bg="#161b22", fg="#e6edf3", selectcolor="#0d1117", activebackground="#161b22",
            activeforeground="#fff", font=("Segoe UI", 9, "bold"), command=self.toggle_lnk
        ).pack(anchor="w", padx=10, pady=(2, 7))

        # Action buttons
        row1 = tk.Frame(root, bg="#0d1117")
        row1.pack(fill="x", padx=14, pady=(0, 8))
        tk.Button(row1, text="Başlat / Kontrol", bg="#2563eb", fg="#fff", relief="flat",
                  font=("Segoe UI", 9, "bold"), command=self.run_check_async).pack(side="left", expand=True, fill="x", padx=(0, 4), ipady=7)
        tk.Button(row1, text="Durdur", bg="#374151", fg="#fff", relief="flat",
                  font=("Segoe UI", 9), command=self.stop_all).pack(side="left", expand=True, fill="x", padx=(4, 0), ipady=7)

        row2 = tk.Frame(root, bg="#0d1117")
        row2.pack(fill="x", padx=14, pady=(0, 8))
        tk.Button(row2, text="Kurulum Sihirbazı", bg="#1f2937", fg="#e5e7eb", relief="flat",
                  font=("Segoe UI", 9), command=self.open_wizard).pack(side="left", expand=True, fill="x", padx=(0, 4), ipady=6)
        tk.Button(row2, text="</> Kodlar", bg="#0f766e", fg="#fff", relief="flat",
                  font=("Segoe UI", 9, "bold"), command=self.open_codes).pack(side="left", expand=True, fill="x", padx=(4, 0), ipady=6)

        adm = "Yönetici: EVET (UAC aktif)" if is_admin() else "Yönetici: HAYIR (Sağ tık → Yönetici)"
        tk.Label(root, text=adm, bg="#0d1117", fg="#8b949e", font=("Segoe UI", 8)).pack(pady=(2, 0))

        self.run_check_async()

    def set_state(self, color, title, sub, details, copy_err=False):
        cmap = {"green": "#16a34a", "yellow": "#ca8a04", "red": "#dc2626"}
        bg = cmap.get(color, "#ca8a04")
        self.banner.configure(bg=bg)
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

    def toggle_auto(self):
        want = self.var_auto.get()
        ok, msg = set_autostart(want)
        if not ok:
            self.var_auto.set(not want)
            self.set_state("red", "HATA (Panoya Kopyalandı)", "Yönetici izni gerekiyor.", msg, True)

    def toggle_lnk(self):
        want = self.var_lnk.get()
        ok, msg = set_shortcut(want)
        if not ok:
            self.var_lnk.set(not want)
            self.set_state("red", "HATA (Panoya Kopyalandı)", "Kısayol güncellenemedi.", msg, True)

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
        tk.Checkbutton(w, text="Masaüstü kısayolu oluştur", variable=v1, bg="#0d1117", fg="#e6edf3", selectcolor="#161b22").pack(anchor="w", padx=16, pady=2)
        tk.Checkbutton(w, text="Açılışta yönetici olarak başlat", variable=v2, bg="#0d1117", fg="#e6edf3", selectcolor="#161b22").pack(anchor="w", padx=16, pady=2)
        tk.Checkbutton(w, text="TCP 1234 Firewall kuralını aç", variable=v3, bg="#0d1117", fg="#e6edf3", selectcolor="#161b22").pack(anchor="w", padx=16, pady=2)
        def apply():
            errs = []
            if v1.get():
                ok, m = set_shortcut(True)
                if not ok: errs.append(m)
            if v2.get():
                ok, m = set_autostart(True)
                if not ok: errs.append(m)
            if v3.get() and is_admin():
                ensure_firewall(PORT)
            self.var_lnk.set(is_shortcut_on())
            self.var_auto.set(is_autostart_on())
            if errs:
                self.set_state("red", "HATA (Panoya Kopyalandı)", "Kurulumda hata oldu.", "\n".join(errs), True)
            else:
                messagebox.showinfo(APP_TITLE, "Kurulum tamamlandı!")
            w.destroy()
            self.run_check_async()
        tk.Button(w, text="Uygula ve Bitir", bg="#16a34a", fg="#fff", relief="flat", font=("Segoe UI", 9, "bold"), command=apply).pack(fill="x", padx=16, pady=14, ipady=6)

    def open_codes(self):
        c = tk.Toplevel(self.root)
        c.title("Ham Kodlar & Durum")
        c.geometry("560x420")
        c.configure(bg="#0d1117")
        text = RAW_COMMANDS.replace("<EXE_YOLU>", exe_path()) + "\n--- SON DURUM ---\n" + self.last_diag
        box = scrolledtext.ScrolledText(c, bg="#161b22", fg="#e6edf3", insertbackground="#fff", font=("Consolas", 9), wrap="word")
        box.pack(fill="both", expand=True, padx=12, pady=(12, 8))
        box.insert("1.0", text)
        def copy_all():
            self.root.clipboard_clear()
            self.root.clipboard_append(box.get("1.0", "end-1c"))
            self.root.update()
            messagebox.showinfo(APP_TITLE, "Tüm kodlar panoya kopyalandı!")
        tk.Button(c, text="Hepsini Kopyala", bg="#2563eb", fg="#fff", relief="flat", font=("Segoe UI", 9, "bold"), command=copy_all).pack(fill="x", padx=12, pady=(0, 12), ipady=6)

    def run_check_async(self):
        threading.Thread(target=self._run_check, daemon=True).start()

    def _run_check(self):
        errors = []
        notes = []
        if is_admin():
            ensure_firewall(PORT)

        if not proc_running("easytier"):
            et_exe = find_file([
                r"%ProgramFiles%\easytier-gui\easytier-gui.exe",
                r"%LOCALAPPDATA%\Programs\easytier-gui\easytier-gui.exe",
                r"%USERPROFILE%\Desktop\easytier-gui.lnk",
                r"%USERPROFILE%\Downloads\easytier-gui.exe"
            ])
            if et_exe:
                try: os.startfile(et_exe)
                except Exception as e: errors.append(f"EasyTier açılamadı: {e}")
            else:
                errors.append("EasyTier exe/kısayolu bulunamadı.")

        if not proc_running("LM Studio"):
            lm_exe = find_file([
                r"%LOCALAPPDATA%\Programs\LM Studio\LM Studio.exe",
                r"%LOCALAPPDATA%\LM-Studio\LM Studio.exe",
                r"%ProgramFiles%\LM Studio\LM Studio.exe"
            ])
            if lm_exe:
                try: os.startfile(lm_exe)
                except Exception as e: errors.append(f"LM Studio açılamadı: {e}")
            else:
                errors.append("LM Studio bulunamadı.")

        api = check_lmstudio(PORT)
        if not api:
            ok, msg = start_lmstudio_server(PORT)
            if ok:
                api = check_lmstudio(PORT)
            elif msg:
                notes.append(f"lms: {msg[:80]}")

        ip = get_easytier_ip()
        def ui():
            self.var_auto.set(is_autostart_on())
            self.var_lnk.set(is_shortcut_on())
            if errors:
                self.set_state("red", "HATA (Panoya Kopyalandı)", "Hata metni panoya kopyalandı.", "\n".join(errors), True)
            elif ip and api:
                self.set_state("green", "ÇALIŞIYOR & HAZIR", "Telefondan LM Chat ile bağlanabilirsin.",
                               f"EasyTier IP : {ip}\nLM Studio   : http://{ip}:{PORT}/v1\nFirewall    : {'Açık (Admin)' if is_admin() else 'Admin gerekli'}", False)
            else:
                miss = []
                if not ip: miss.append("EasyTier 10.126.126.x IP bekleniyor...")
                if not api: miss.append("LM Studio Local Server (1234) kapalı.")
                miss.extend(notes)
                self.set_state("yellow", "BEKLİYOR / BAŞLATILIYOR", "Biraz bekleyip tekrar Kontrol'e bas.", "\n".join(miss), False)

        self.root.after(0, ui)

    def stop_all(self):
        for name in ["easytier-gui.exe", "LM Studio.exe"]:
            subprocess.run(["taskkill", "/F", "/IM", name], capture_output=True, creationflags=CREATE_NO_WINDOW)
        self.set_state("yellow", "DURDURULDU", "EasyTier ve LM Studio kapatıldı.", "Başlatmak için 'Başlat / Kontrol'e bas.", False)

if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
