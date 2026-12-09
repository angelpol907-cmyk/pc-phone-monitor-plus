from flask import Flask, render_template, jsonify, request, session, redirect, url_for
from functools import wraps
import psutil
import subprocess
import socket
import secrets
import time
import os
import sys
import glob
import hmac
import math
import threading

app = Flask(__name__)
app.secret_key = os.environ.get("MONITOR_SECRET", secrets.token_hex(32))
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("MONITOR_HTTPS", "0") == "1",
)
PIN = os.environ.get("MONITOR_PIN", "2912")
_login_attempts = {}

# Состояние сети для расчёта скорости (байт/сек)
_last_net = {"bytes_sent": None, "bytes_recv": None, "time": None}
_cpu_temp_cache = {"value": None, "time": 0.0}
_AUDIO_BAND_COUNT = 24
_audio_lock = threading.Lock()
_audio_thread_started = False
_audio_state = {
    "available": False,
    "spotify": False,
    "playing": False,
    "status": "Визуализатор ещё не запущен",
    "bars": [0] * _AUDIO_BAND_COUNT,
    "level": 0,
}


def _get_audio_state():
    with _audio_lock:
        return dict(_audio_state)


def _set_audio_state(**values):
    with _audio_lock:
        _audio_state.update(values)


def _spotify_is_running():
    for process in psutil.process_iter(["name"]):
        try:
            if (process.info.get("name") or "").casefold() == "spotify.exe":
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return False


def _audio_monitor_loop():
    try:
        import numpy as np
        import soundcard as sc
    except Exception:
        _set_audio_state(
            available=False,
            status="Установите зависимости из requirements-audio.txt",
        )
        return

    _set_audio_state(available=True, status="Ожидает запуска Spotify")
    microphone = None
    last_process_check = 0.0
    spotify_running = False

    while True:
        now = time.monotonic()
        if now - last_process_check >= 1.0:
            spotify_running = _spotify_is_running()
            last_process_check = now

        if not spotify_running:
            microphone = None
            _set_audio_state(
                available=True,
                spotify=False,
                playing=False,
                status="Откройте Spotify и включите музыку",
                bars=[0] * _AUDIO_BAND_COUNT,
                level=0,
            )
            time.sleep(0.35)
            continue

        try:
            if microphone is None:
                speaker = sc.default_speaker()
                if speaker is None:
                    raise RuntimeError("Аудиоустройство вывода не найдено")
                microphone = sc.get_microphone(id=str(speaker.name), include_loopback=True)
                _set_audio_state(status="Spotify открыт — ожидаю звук")

            sample_rate = 22050
            samples = microphone.record(samplerate=sample_rate, numframes=2048)
            mono = np.asarray(samples, dtype=np.float32)
            if mono.ndim > 1:
                mono = mono.mean(axis=1)
            if mono.size == 0:
                continue

            level = float(np.sqrt(np.mean(np.square(mono))))
            spectrum = np.abs(np.fft.rfft(mono * np.hanning(mono.size)))
            frequencies = np.fft.rfftfreq(mono.size, d=1.0 / sample_rate)
            edges = np.geomspace(55, 10000, _AUDIO_BAND_COUNT + 1)
            bars = []
            for index in range(_AUDIO_BAND_COUNT):
                band = spectrum[(frequencies >= edges[index]) & (frequencies < edges[index + 1])]
                amplitude = float(np.sqrt(np.mean(np.square(band)))) if band.size else 0.0
                decibels = 20 * math.log10(max(amplitude, 1e-7))
                bars.append(round(max(0, min(100, (decibels + 65) * 1.55))))

            playing = level >= 0.0015
            _set_audio_state(
                available=True,
                spotify=True,
                playing=playing,
                status="Играет музыка" if playing else "Spotify открыт — ожидаю звук",
                bars=bars if playing else [0] * _AUDIO_BAND_COUNT,
                level=round(min(100, level * 3000)),
            )
        except Exception:
            microphone = None
            _set_audio_state(
                available=False,
                spotify=True,
                playing=False,
                status="Не удалось захватить звук устройства вывода",
                bars=[0] * _AUDIO_BAND_COUNT,
                level=0,
            )
            time.sleep(1.0)


def start_audio_monitor():
    global _audio_thread_started
    if _audio_thread_started:
        return
    _audio_thread_started = True
    threading.Thread(target=_audio_monitor_loop, name="audio-visualizer", daemon=True).start()


def _find_first_existing(patterns):
    for pat in patterns:
        if not pat:
            continue
        expanded = os.path.expandvars(pat)
        if "*" in expanded or "?" in expanded:
            matches = glob.glob(expanded)
            for m in matches:
                if os.path.isfile(m):
                    return m
        elif os.path.isfile(expanded):
            return expanded
    return None


def _get_desktop_and_startmenu_shortcuts():
    dirs = [
        os.path.expandvars(r"%USERPROFILE%\Desktop"),
        os.path.expandvars(r"%PUBLIC%\Desktop"),
        os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"),
        os.path.expandvars(r"%PROGRAMDATA%\Microsoft\Windows\Start Menu\Programs"),
    ]
    # Также проверяем OneDrive Desktop, если используется
    od_desktop = os.path.expandvars(r"%USERPROFILE%\OneDrive\Desktop")
    if os.path.isdir(od_desktop):
        dirs.append(od_desktop)
    return [d for d in dirs if os.path.isdir(d)]


# Белый список приложений для безопасного запуска
ALLOWED_APPS = {
    "steam": {
        "name": "Steam",
        "paths": [
            r"C:\Program Files (x86)\Steam\steam.exe",
            r"C:\Program Files\Steam\steam.exe",
        ],
        "keywords": ["steam"],
        "uri": "steam://open/main",
    },
    "discord": {
        "name": "Discord",
        "paths": [
            r"%LOCALAPPDATA%\Discord\Update.exe",
        ],
        "args": ["--processStart", "Discord.exe"],
        "keywords": ["discord"],
        "uri": "discord://",
    },
    "telegram": {
        "name": "Telegram",
        "paths": [
            r"%APPDATA%\Telegram Desktop\Telegram.exe",
            r"%LOCALAPPDATA%\Telegram Desktop\Telegram.exe",
            r"C:\Program Files\Telegram Desktop\Telegram.exe",
        ],
        "keywords": ["telegram"],
        "uri": "tg://",
    },
    "chrome": {
        "name": "Chrome",
        "paths": [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
        ],
        "keywords": ["google chrome", "chrome"],
        "cmd": "chrome",
    },
    "cs2": {
        "name": "CS2",
        "paths": [],
        "keywords": ["counter-strike 2", "cs2"],
        "uri": "steam://rungameid/730",
    },
    "minecraft": {
        "name": "Minecraft",
        "paths": [
            r"C:\Program Files (x86)\Minecraft Launcher\MinecraftLauncher.exe",
            r"C:\Program Files\Minecraft Launcher\MinecraftLauncher.exe",
            r"%LOCALAPPDATA%\Programs\minecraft-launcher\MinecraftLauncher.exe",
            r"%APPDATA%\.minecraft\TLauncher.exe",
        ],
        "keywords": ["minecraft", "tlauncher"],
        "uri": "minecraft://",
    },
    "incy": {
        "name": "Incy",
        "paths": [
            r"%USERPROFILE%\Desktop\Incy.exe",
            r"%USERPROFILE%\Desktop\incy.exe",
            r"%USERPROFILE%\Desktop\Incy\Incy.exe",
            r"%USERPROFILE%\Downloads\Incy.exe",
            r"%USERPROFILE%\Downloads\Incy\Incy.exe",
            r"%LOCALAPPDATA%\Programs\Incy\Incy.exe",
            r"%LOCALAPPDATA%\Incy\Incy.exe",
            r"%APPDATA%\Incy\Incy.exe",
            r"C:\Program Files\Incy\Incy.exe",
            r"C:\Program Files (x86)\Incy\Incy.exe",
            r"C:\Incy\Incy.exe",
            r"D:\Incy\Incy.exe",
        ],
        "keywords": ["incy"],
    },
    "utorrent": {
        "name": "uTorrent",
        "paths": [
            r"%APPDATA%\uTorrent\uTorrent.exe",
            r"%APPDATA%\uTorrent Web\utweb.exe",
            r"%LOCALAPPDATA%\uTorrent\uTorrent.exe",
            r"C:\Program Files (x86)\uTorrent\uTorrent.exe",
            r"C:\Program Files\uTorrent\uTorrent.exe",
        ],
        "keywords": ["utorrent", "µtorrent"],
        "uri": "magnet:",
    },
    "x360ce": {
        "name": "x360ce",
        "paths": [
            r"%USERPROFILE%\Desktop\x360ce.exe",
            r"%USERPROFILE%\Desktop\x360ce\x360ce.exe",
            r"%USERPROFILE%\Desktop\*\x360ce.exe",
            r"%USERPROFILE%\Downloads\x360ce.exe",
            r"%USERPROFILE%\Downloads\*\x360ce.exe",
            r"C:\x360ce\x360ce.exe",
            r"C:\Program Files\x360ce\x360ce.exe",
            r"C:\Program Files (x86)\x360ce\x360ce.exe",
            r"D:\x360ce\x360ce.exe",
        ],
        "keywords": ["x360ce"],
    },
    "spotify": {
        "name": "Spotify",
        "paths": [
            r"%APPDATA%\Spotify\Spotify.exe",
            r"%LOCALAPPDATA%\Microsoft\WindowsApps\Spotify.exe",
        ],
        "keywords": ["spotify"],
        "uri": "spotify:",
    },
    "firefox": {
        "name": "Firefox",
        "paths": [
            r"C:\Program Files\Mozilla Firefox\firefox.exe",
            r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
            r"%LOCALAPPDATA%\Mozilla Firefox\firefox.exe",
        ],
        "keywords": ["firefox"],
        "cmd": "firefox",
    },
    "epicgames": {
        "name": "Epic Games",
        "paths": [
            r"C:\Program Files (x86)\Epic Games\Launcher\Portal\Binaries\Win32\EpicGamesLauncher.exe",
            r"C:\Program Files (x86)\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe",
            r"C:\Program Files\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe",
            r"C:\Program Files\Epic Games\Launcher\Portal\Binaries\Win32\EpicGamesLauncher.exe",
        ],
        "keywords": ["epic games"],
        "uri": "com.epicgames.launcher://",
    },
}

ALLOWED_POWER_ACTIONS = {"lock", "restart", "shutdown"}


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("authenticated"):
            if request.path.startswith("/api/"):
                return jsonify({"error": "unauthorized"}), 401
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper


def get_lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def _read_windows_cpu_temp():
    # Источники температуры CPU на Windows 10/11 (в порядке надёжности):
    # 1. LibreHardwareMonitor / OpenHardwareMonitor WMI
    # 2. Реестр AIDA64 / HWiNFO / CoreTemp (если запущена любая из утилит мониторинга)
    # 3. WMI Win32_PerfFormattedData_Counters_ThermalZoneInformation (работает БЕЗ прав администратора!)
    # 4. WMI MSAcpi_ThermalZoneTemperature (работает при запуске от имени администратора)
    ps_script = r"""
$temp = $null

# 1. LibreHardwareMonitor / OpenHardwareMonitor
foreach ($ns in @('root/LibreHardwareMonitor', 'root/OpenHardwareMonitor')) {
    if (-not $temp) {
        try {
            $s = Get-CimInstance -Namespace $ns -ClassName Sensor -ErrorAction Stop |
                 Where-Object { $_.SensorType -eq 'Temperature' -and ($_.Name -match 'CPU|Package|Tctl|Tdie|Core') } |
                 Select-Object -First 1
            if ($s -and $s.Value -gt 5 -and $s.Value -lt 125) {
                $temp = [double]$s.Value
            }
        } catch {}
    }
}

# 2. Реестр AIDA64 / HWiNFO64 (если пользователь держит их в фоне)
if (-not $temp) {
    foreach ($regPath in @('HKCU:\Software\FinalWire\AIDA64\SensorValues', 'HKCU:\Software\HWiNFO64\VSB')) {
        if (-not $temp -and (Test-Path $regPath)) {
            try {
                $props = Get-ItemProperty -Path $regPath -ErrorAction Stop
                foreach ($p in $props.PSObject.Properties) {
                    if ($p.Name -match 'TCPU|CPU' -and $p.Value -match '^\d+(\.\d+)?$') {
                        $v = [double]$p.Value
                        if ($v -gt 15 -and $v -lt 125) { $temp = $v; break }
                    }
                }
            } catch {}
        }
    }
}

# 3. Win32_PerfFormattedData_Counters_ThermalZoneInformation (доступен без прав администратора)
if (-not $temp) {
    try {
        $zones = Get-CimInstance -ClassName Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction Stop
        foreach ($z in $zones) {
            if ($z.Temperature -gt 200) {
                # В Кельвинах (например 318 K -> 45 C)
                $c = $z.Temperature - 273.15
                if ($c -gt 15 -and $c -lt 125) { $temp = $c; break }
            } elseif ($z.Temperature -gt 15 -and $z.Temperature -lt 125) {
                $temp = [double]$z.Temperature
                break
            }
        }
    } catch {}
}

# 4. MSAcpi_ThermalZoneTemperature (требует запуск от администратора)
if (-not $temp) {
    try {
        $acpi = Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop | Select-Object -First 1
        if ($acpi -and $acpi.CurrentTemperature -gt 0) {
            $c = ($acpi.CurrentTemperature / 10.0) - 273.15
            if ($c -gt 15 -and $c -lt 125) { $temp = $c }
        }
    } catch {}
}

if ($temp) {
    [math]::Round($temp)
}
"""
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=2.5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = res.stdout.strip()
        if out:
            val = int(float(out.replace(",", ".")))
            if 15 <= val <= 125:
                return val
    except Exception:
        pass
    return None


def get_cpu_temp():
    global _cpu_temp_cache
    now = time.time()
    # Кэшируем на 2 секунды, чтобы PowerShell не нагружал CPU каждую секунду
    if now - _cpu_temp_cache["time"] < 2.0:
        return _cpu_temp_cache["value"]

    val = None
    try:
        if hasattr(psutil, "sensors_temperatures"):
            temps = psutil.sensors_temperatures()
            if temps:
                for key in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz"):
                    if key in temps and temps[key]:
                        cur = temps[key][0].current
                        if cur and 10 < cur < 130:
                            val = round(cur)
                            break
                if val is None:
                    for entries in temps.values():
                        if entries and entries[0].current and 10 < entries[0].current < 130:
                            val = round(entries[0].current)
                            break
    except Exception:
        pass

    if val is None and sys.platform == "win32":
        val = _read_windows_cpu_temp()

    _cpu_temp_cache = {"value": val, "time": now}
    return val


def nvidia_stats():
    cmd = [
        "nvidia-smi",
        "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,clocks.gr",
        "--format=csv,noheader,nounits"
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=2, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        )
        line = result.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in line.split(",")]
        return {
            "available": True,
            "name": parts[0],
            "load": int(float(parts[1])),
            "memory_used": int(float(parts[2])),
            "memory_total": int(float(parts[3])),
            "temperature": int(float(parts[4])),
            "clock": int(float(parts[5]))
        }
    except Exception:
        return {"available": False, "name": "Видеокарта не обнаружена"}


def format_speed(bytes_per_sec):
    if bytes_per_sec < 1024:
        return f"{int(bytes_per_sec)} B/s"
    kb = bytes_per_sec / 1024.0
    if kb < 1024:
        return f"{kb:.1f} KB/s"
    mb = kb / 1024.0
    return f"{mb:.2f} MB/s"


def get_network_stats():
    global _last_net
    now = time.time()
    net = psutil.net_io_counters()
    down_speed = 0.0
    up_speed = 0.0

    if _last_net["time"] is not None:
        dt = max(0.1, now - _last_net["time"])
        down_speed = max(0.0, (net.bytes_recv - _last_net["bytes_recv"]) / dt)
        up_speed = max(0.0, (net.bytes_sent - _last_net["bytes_sent"]) / dt)

    _last_net = {
        "bytes_sent": net.bytes_sent,
        "bytes_recv": net.bytes_recv,
        "time": now,
    }

    return {
        "down_speed": format_speed(down_speed),
        "up_speed": format_speed(up_speed),
        "sent": round(net.bytes_sent / 1024**2, 1),
        "received": round(net.bytes_recv / 1024**2, 1),
    }


def _find_shortcut_by_keywords(keywords):
    if sys.platform != "win32" or not keywords:
        return None
    for base_dir in _get_desktop_and_startmenu_shortcuts():
        for root, _, files in os.walk(base_dir):
            for fname in files:
                low = fname.lower()
                if low.endswith((".lnk", ".url", ".exe")):
                    for kw in keywords:
                        if kw.lower() in low:
                            return os.path.join(root, fname)
    return None


def launch_whitelisted_app(app_id):
    info = ALLOWED_APPS.get(app_id)
    if not info:
        return False, "Приложение не разрешено"

    # 1. Поиск исполняемого файла по известным путям (с поддержкой масок)
    exe_path = _find_first_existing(info.get("paths", []))
    if exe_path:
        args = [exe_path] + info.get("args", [])
        subprocess.Popen(
            args,
            cwd=os.path.dirname(exe_path),
            shell=False,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) if sys.platform == "win32" else 0
        )
        return True, f"Запущено: {info['name']}"

    # 2. Поиск ярлыка на рабочем столе или в меню Пуск (удобно для Incy, x360ce и др.)
    shortcut = _find_shortcut_by_keywords(info.get("keywords", []))
    if shortcut and sys.platform == "win32":
        os.startfile(shortcut)
        return True, f"Запущено: {info['name']}"

    # 3. Попытка открыть через URI-протокол Windows
    uri = info.get("uri")
    if uri and sys.platform == "win32":
        try:
            os.startfile(uri)
            return True, f"Запущено: {info['name']}"
        except OSError:
            pass

    # 4. Команда в PATH (например chrome, firefox)
    cmd = info.get("cmd")
    if cmd and sys.platform == "win32":
        subprocess.Popen(["cmd", "/c", "start", "", cmd], shell=False)
        return True, f"Запущено: {info['name']}"

    return False, f"Не удалось найти {info['name']} на ПК"


@app.route("/")
def index():
    if not session.get("authenticated"):
        return redirect(url_for("login"))
    return render_template("index.html", hostname=socket.gethostname())


@app.route("/login", methods=["GET", "POST"])
def login():
    error = ""
    client_ip = request.remote_addr or "unknown"
    now = time.time()
    attempts = [stamp for stamp in _login_attempts.get(client_ip, []) if now - stamp < 300]
    if request.method == "POST":
        if len(attempts) >= 5:
            error = "Слишком много попыток. Подождите 5 минут и попробуйте снова."
        elif hmac.compare_digest(request.form.get("pin", ""), PIN):
            _login_attempts.pop(client_ip, None)
            session["authenticated"] = True
            return redirect(url_for("index"))
        else:
            attempts.append(now)
            _login_attempts[client_ip] = attempts
            error = "Неверный PIN-код"
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


def get_top_processes(limit=6):
    processes = []
    for proc in psutil.process_iter(["pid", "name", "memory_percent", "memory_info"]):
        try:
            info = proc.info
            memory = info.get("memory_info")
            processes.append({
                "pid": info.get("pid"),
                "name": info.get("name") or "Неизвестный процесс",
                "memory_percent": round(info.get("memory_percent") or 0, 1),
                "memory_mb": round(memory.rss / 1024**2) if memory else 0,
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return sorted(processes, key=lambda item: item["memory_mb"], reverse=True)[:limit]


@app.route("/api/stats")
@login_required
def stats():
    cpu = psutil.cpu_percent(interval=0.2)
    cpu_temp = get_cpu_temp()
    vm = psutil.virtual_memory()
    system_drive = os.environ.get("SystemDrive", "C:")
    disk_path = system_drive + "\\" if sys.platform == "win32" else "/"
    disk = psutil.disk_usage(disk_path)
    gpu = nvidia_stats()
    net = get_network_stats()
    try:
        battery_info = psutil.sensors_battery()
        battery = {
            "available": battery_info is not None,
            "percent": round(battery_info.percent) if battery_info else None,
            "plugged": battery_info.power_plugged if battery_info else None,
        }
    except (AttributeError, OSError):
        battery = {"available": False, "percent": None, "plugged": None}

    return jsonify({
        "time": time.strftime("%H:%M:%S"),
        "hostname": socket.gethostname(),
        "uptime_seconds": max(0, int(time.time() - psutil.boot_time())),
        "cpu": {
            "load": cpu,
            "cores": psutil.cpu_count(logical=True),
            "temperature": cpu_temp,
        },
        "ram": {
            "used": round(vm.used / 1024**3, 1),
            "total": round(vm.total / 1024**3, 1),
            "percent": vm.percent,
        },
        "disk": {
            "used": round(disk.used / 1024**3, 1),
            "total": round(disk.total / 1024**3, 1),
            "percent": disk.percent,
        },
        "gpu": gpu,
        "network": net,
        "battery": battery,
        "audio": _get_audio_state(),
        "top_processes": get_top_processes(),
    })


@app.route("/api/launch", methods=["POST"])
@login_required
def api_launch():
    data = request.get_json(silent=True) or {}
    app_id = str(data.get("app", "")).strip().lower()
    if app_id not in ALLOWED_APPS:
        return jsonify({"ok": False, "message": "Неизвестное или запрещённое приложение"}), 400
    try:
        ok, msg = launch_whitelisted_app(app_id)
        return jsonify({"ok": ok, "message": msg}), (200 if ok else 404)
    except Exception as e:
        return jsonify({"ok": False, "message": f"Ошибка запуска: {e}"}), 500


@app.route("/api/power", methods=["POST"])
@login_required
def api_power():
    data = request.get_json(silent=True) or {}
    action = str(data.get("action", "")).strip().lower()
    if action not in ALLOWED_POWER_ACTIONS:
        return jsonify({"ok": False, "message": "Недопустимая команда"}), 400

    if sys.platform != "win32":
        return jsonify({"ok": False, "message": "Доступно только в Windows"}), 400

    try:
        if action == "lock":
            subprocess.Popen(["rundll32.exe", "user32.dll,LockWorkStation"], shell=False)
            return jsonify({"ok": True, "message": "Компьютер заблокирован"})
        elif action == "restart":
            subprocess.Popen(["shutdown", "/r", "/t", "3"], shell=False)
            return jsonify({"ok": True, "message": "Перезагрузка через 3 сек..."})
        elif action == "shutdown":
            subprocess.Popen(["shutdown", "/s", "/t", "3"], shell=False)
            return jsonify({"ok": True, "message": "Выключение через 3 сек..."})
    except Exception as e:
        return jsonify({"ok": False, "message": f"Ошибка выполнения: {e}"}), 500


if __name__ == "__main__":
    # Прогрев счётчика CPU и сети
    start_audio_monitor()
    psutil.cpu_percent(interval=None)
    get_network_stats()
    print("\n=== PC PHONE MONITOR PLUS ===")
    print("Откройте на телефоне адрес:")
    print(f"http://{get_lan_ip()}:5000")
    print(f"PIN: {PIN}")
    print("Телефон и компьютер должны быть в одной Wi-Fi сети.\n")
    app.run(host="0.0.0.0", port=5000, debug=False)
