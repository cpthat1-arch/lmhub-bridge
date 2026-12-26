import os, sys, json, ctypes, subprocess, threading, urllib.request, socket
import tkinter as tk
from tkinter import messagebox

APP_TITLE = "LM Hub Bridge"
CFG_PATH = os.path.join(os.environ.get("USERPROFILE", "."), "lmhub_bridge.json")
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False

def find_file(candidates):
    for p in candidates:
        p = os.path.expandvars(p)
        if os.path.exists(p):
            return p
    return None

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

def check_lmstudio(port=1234):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/models", timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False

def ensure_firewall(port=1234):
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"if (!(Get-NetFirewallRule -DisplayName 'LMStudio-{port}' -ErrorAction SilentlyContinue)) "
             f"{{ New-NetFirewallRule -DisplayName 'LMStudio-{port}' -Direction Inbound -Protocol TCP -LocalPort {port} -Action Allow }}"],
            capture_output=True, text=True, timeout=6, creationflags=CREATE_NO_WINDOW
        )
        return True
    except Exception:
        return False

def enable_autostart():
    exe = sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__)
    cmd = [
        "schtasks", "/Create", "/TN", "LMHubBridge", "/TR", f'"{exe}"',
        "/SC", "ONLOGON", "/RL", "HIGHEST", "/F"
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
    return r.returncode == 0, (r.stdout + r.stderr).strip()

def create_desktop_shortcut():
    exe = sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__)
    desk = os.path.join(os.environ.get("USERPROFILE", "."), "Desktop", "LM Hub Bridge.lnk")
    ps = (
        "$ws=New-Object -ComObject WScript.Shell;"
        + f"$lnk=$ws.CreateShortcut('{desk}');"
        + f"$lnk.TargetPath='{exe}';"
        + f"$lnk.IconLocation='{exe},0';"
        + "$lnk.Save()"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
    return r.returncode == 0, (r.stdout + r.stderr).strip()

def proc_running(substr):
    try:
        r = subprocess.run(["tasklist"], capture_output=True, text=True, timeout=4, creationflags=CREATE_NO_WINDOW)
        return substr.lower() in r.stdout.lower()
    except Exception:
        return False

class App:
    def __init__(self, root):
        self.root = root
        root.title(APP_TITLE)
        root.geometry("400x340")
        root.resizable(False, False)
        root.configure(bg="#0d1117")
        try:
            ico = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(__file__)), "app.ico")
            if os.path.exists(ico):
                root.iconbitmap(ico)
        except Exception:
            pass

        self.banner = tk.Frame(root, bg="#ca8a04", height=84)
        self.banner.pack(fill="x", padx=14, pady=(14, 10))
        self.banner.pack_propagate(False)

        self.lbl_title = tk.Label(self.banner, text="BAŞLATILIYOR...", bg="#ca8a04", fg="#fff", font=("Segoe UI", 13, "bold"))
        self.lbl_title.pack(anchor="w", padx=12, pady=(14, 2))
        self.lbl_sub = tk.Label(self.banner, text="EasyTier ve LM Studio kontrol ediliyor", bg="#ca8a04", fg="#f3f4f6", font=("Segoe UI", 9))
        self.lbl_sub.pack(anchor="w", padx=12)

        self.info = tk.Label(root, text="", bg="#161b22", fg="#e6edf3", font=("Consolas", 9),
                             justify="left", anchor="nw", padx=10, pady=10, relief="solid", bd=1)
        self.info.pack(fill="x", padx=14, pady=(0, 12), ipady=10)

        row1 = tk.Frame(root, bg="#0d1117")
        row1.pack(fill="x", padx=14, pady=(0, 8))
        tk.Button(row1, text="Başlat / Kontrol", bg="#2563eb", fg="#fff", relief="flat",
                  font=("Segoe UI", 9, "bold"), command=self.run_check_async).pack(side="left", expand=True, fill="x", padx=(0, 4), ipady=6)
        tk.Button(row1, text="Durdur", bg="#374151", fg="#fff", relief="flat",
                  font=("Segoe UI", 9), command=self.stop_all).pack(side="left", expand=True, fill="x", padx=(4, 0), ipady=6)

        row2 = tk.Frame(root, bg="#0d1117")
        row2.pack(fill="x", padx=14, pady=(0, 8))
        tk.Button(row2, text="Açılışta Yönetici Başlat", bg="#1f2937", fg="#e5e7eb", relief="flat",
                  font=("Segoe UI", 9), command=self.do_autostart).pack(side="left", expand=True, fill="x", padx=(0, 4), ipady=6)
        tk.Button(row2, text="Masaüstü Kısayol", bg="#1f2937", fg="#e5e7eb", relief="flat",
                  font=("Segoe UI", 9), command=self.do_shortcut).pack(side="left", expand=True, fill="x", padx=(4, 0), ipady=6)

        adm = "Yönetici: EVET" if is_admin() else "Yönetici: HAYIR (firewall/açılış için sağ tık → Yönetici)"
        self.lbl_adm = tk.Label(root, text=adm, bg="#0d1117", fg="#8b949e", font=("Segoe UI", 8))
        self.lbl_adm.pack(pady=(2, 0))

        self.run_check_async()

    def set_state(self, color, title, sub, details, copy_err=False):
        cmap = {"green": "#16a34a", "yellow": "#ca8a04", "red": "#dc2626"}
        bg = cmap.get(color, "#ca8a04")
        self.banner.configure(bg=bg)
        self.lbl_title.configure(bg=bg, text=title)
        self.lbl_sub.configure(bg=bg, text=sub)
        self.info.configure(text=details)
        if copy_err and details:
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(details)
                self.root.update()
            except Exception:
                pass

    def run_check_async(self):
        threading.Thread(target=self._run_check, daemon=True).start()

    def _run_check(self):
        errors = []
        if is_admin():
            ensure_firewall(1234)

        if not proc_running("easytier"):
            et_exe = find_file([
                r"%ProgramFiles%\easytier-gui\easytier-gui.exe",
                r"%LOCALAPPDATA%\Programs\easytier-gui\easytier-gui.exe",
                r"%USERPROFILE%\Desktop\easytier-gui.lnk",
                r"%USERPROFILE%\Downloads\easytier-gui.exe"
            ])
            if et_exe:
                try:
                    os.startfile(et_exe)
                except Exception as e:
                    errors.append(f"EasyTier açılamadı: {e}")
            else:
                errors.append("EasyTier exe/kısayolu bulunamadı.")

        if not proc_running("LM Studio"):
            lm_exe = find_file([
                r"%LOCALAPPDATA%\Programs\LM Studio\LM Studio.exe",
                r"%LOCALAPPDATA%\LM-Studio\LM Studio.exe",
                r"%ProgramFiles%\LM Studio\LM Studio.exe"
            ])
            if lm_exe:
                try:
                    os.startfile(lm_exe)
                except Exception as e:
                    errors.append(f"LM Studio açılamadı: {e}")
            else:
                errors.append("LM Studio bulunamadı.")

        ip = get_easytier_ip()
        api = check_lmstudio(1234)

        def ui():
            if errors:
                self.set_state("red", "HATA (Panoya Kopyalandı)", "Hata metnini yapıştırabilirsin.", "\n".join(errors), True)
            elif ip and api:
                self.set_state("green", "ÇALIŞIYOR & HAZIR", "Telefondan LM Chat ile bağlanabilirsin.",
                               f"EasyTier IP : {ip}\nLM Studio   : http://{ip}:1234/v1\nFirewall    : {'Açık (Admin)' if is_admin() else 'Admin gerekli'}", False)
            else:
                miss = []
                if not ip:
                    miss.append("EasyTier 10.126.126.x IP bekleniyor...")
                if not api:
                    miss.append("LM Studio Local Server (1234) kapalı.")
                self.set_state("yellow", "BEKLİYOR / BAŞLATILIYOR", "Biraz bekleyip tekrar Kontrol'e bas.", "\n".join(miss), False)

        self.root.after(0, ui)

    def stop_all(self):
        for name in ["easytier-gui.exe", "LM Studio.exe"]:
            subprocess.run(["taskkill", "/F", "/IM", name], capture_output=True, creationflags=CREATE_NO_WINDOW)
        self.set_state("yellow", "DURDURULDU", "EasyTier ve LM Studio kapatıldı.", "Başlatmak için 'Başlat / Kontrol'e bas.", False)

    def do_autostart(self):
        ok, msg = enable_autostart()
        if ok:
            messagebox.showinfo(APP_TITLE, "Açılışta yönetici olarak otomatik başlatma ayarlandı.")
        else:
            self.set_state("red", "HATA (Panoya Kopyalandı)", "Yönetici olarak çalıştırıp tekrar dene.", msg, True)

    def do_shortcut(self):
        ok, msg = create_desktop_shortcut()
        if ok:
            messagebox.showinfo(APP_TITLE, "Masaüstüne 'LM Hub Bridge' kısayolu eklendi.")
        else:
            self.set_state("red", "HATA (Panoya Kopyalandı)", "Kısayol oluşturulamadı.", msg, True)

if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
