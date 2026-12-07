#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SmartSpine — контроль осанки за компьютером.

Следит за позой через веб-камеру (MediaPipe Pose), показывает уведомление
в правом нижнем углу, если неправильная поза держится слишком долго.
Видео обрабатывается локально и никуда не отправляется.
"""

import argparse
import ctypes
import json
import logging
import logging.handlers
import math
import os
import queue
import sys
import threading
import time
import winsound

import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageTk
import tkinter as tk

import mediapipe as mp
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision
import pystray

APP_ID = "SmartSpine"
APP_NAME = "SmartSpine"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
MODEL_PATH = os.path.join(BASE_DIR, "models", "pose_landmarker_lite.task")
LOG_DIR = os.path.join(BASE_DIR, "logs")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

FEATURE_KEYS = ("head_drop", "forward", "head_size", "tilt", "torso_lean", "head_side")

# --- палитра -------------------------------------------------------------
BG = "#0a0f1e"
PANEL = "#121a30"
PANEL2 = "#1c2742"
ACCENT = "#7c6cff"
ACCENT_SOFT = "#22d3ee"
TEXT = "#e8ecf8"
MUTED = "#8b96b0"
GOOD = "#34d399"
WARN = "#fbbf24"
BAD = "#f87171"

STATUS_MAP = {
    "starting": ("Запуск…", MUTED),
    "good": ("Осанка в норме", GOOD),
    "bad": ("Плохая осанка", BAD),
    "calibrating": ("Калибровка…", WARN),
    "no_person": ("Вас не видно в кадре", MUTED),
    "no_baseline": ("Нужна калибровка", WARN),
    "paused": ("Пауза", "#6b7690"),
    "error": ("Камера недоступна", BAD),
}

DEFAULT_CONFIG = {
    "camera_index": 0,
    "process_fps": 3,
    "calibration_seconds": 3.0,
    "bad_seconds": 8.0,
    "alert_cooldown_seconds": 90.0,
    "alert_auto_hide_seconds": 20,
    "pause_minutes": 30,
    "sound": True,
    "thresholds": {
        "head_drop": 0.10,
        "forward": 0.18,
        "head_size": 0.12,
        "tilt": 0.03,
        "torso_lean": 0.07,
        "head_side": 0.05,
    },
    "baseline": None,
}


# --------------------------------------------------------------------------
# Вспомогательные функции
# --------------------------------------------------------------------------

def deep_merge(base, extra):
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = deep_merge(cfg, json.load(f))
    except FileNotFoundError:
        pass
    except Exception:
        logging.exception("Не удалось прочитать config.json")
    return cfg


def save_config(cfg):
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)


def setup_logging():
    os.makedirs(LOG_DIR, exist_ok=True)
    handlers = [
        logging.handlers.RotatingFileHandler(
            os.path.join(LOG_DIR, "smartspine.log"),
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8",
        )
    ]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(threadName)s: %(message)s",
        handlers=handlers,
    )


def work_area():
    """Рабочая область экрана без панели задач."""
    try:
        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        r = RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)
        if r.right > r.left and r.bottom > r.top:
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return 0, 0, 1920, 1080


def _rgb(color):
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def blend(c1, c2, t):
    a, b = _rgb(c1), _rgb(c2)
    return "#%02x%02x%02x" % tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def rounded_rect(canvas, x1, y1, x2, y2, r, **kw):
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [
        x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1,
        x2, y1, x2, y1 + r, x2, y1 + r, x2, y2 - r, x2, y2 - r,
        x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, **kw)


def draw_gradient(canvas, w, h, c1, c2):
    a, b = _rgb(c1), _rgb(c2)
    for y in range(h):
        t = y / max(1, h - 1)
        color = "#%02x%02x%02x" % tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
        canvas.create_line(0, y, w, y, fill=color, tags="grad")


def draw_spine(canvas, cx, top, height, color, width=5):
    """Стилизованный позвоночник."""
    segs = 5
    head_r = max(2, width * 0.9)
    canvas.create_oval(cx - head_r, top, cx + head_r, top + 2 * head_r,
                       fill=color, outline="")
    y0 = top + 2 * head_r + 3
    step = (height - 2 * head_r - 3) / segs
    for i in range(segs):
        y = y0 + step * i
        half = width * (0.55 + 0.45 * (1 - abs(i - (segs - 1) / 2) / (segs / 2)))
        canvas.create_line(cx - half, y, cx + half, y, fill=color,
                           width=max(2, int(width * 0.75)), capstyle="round")


def make_tray_image(color, size=64):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((3, 3, size - 3, size - 3), fill=color)
    cx = size // 2
    d.ellipse((cx - 4, 10, cx + 4, 18), fill=(255, 255, 255, 255))
    for i, y in enumerate((22, 28, 34, 40, 46)):
        hw = (6, 8, 9, 8, 6)[i]
        d.rounded_rectangle((cx - hw, y, cx + hw, y + 4), radius=2,
                            fill=(255, 255, 255, 255))
    return img


def autostart_command():
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        cand = exe[: -len("python.exe")] + "pythonw.exe"
        if os.path.exists(cand):
            exe = cand
    script = os.path.join(BASE_DIR, "smartspine.py")
    return f'"{exe}" "{script}" --autostart'


def is_autostart_enabled():
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            val, _ = winreg.QueryValueEx(k, APP_ID)
            return bool(val)
    except Exception:
        return False


def set_autostart(enabled):
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if enabled:
            winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, APP_ID)
            except FileNotFoundError:
                pass


_mutex = None


def ensure_single_instance():
    """Не даёт запустить две копии одновременно."""
    global _mutex
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _mutex = k32.CreateMutexW(None, False, "Local\\SmartSpineSingleton")
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            return False
    except Exception:
        pass
    return True


# --------------------------------------------------------------------------
# Геометрия позы
# --------------------------------------------------------------------------

def extract_features(lms, w, h, world=None):
    """Считает нормализованные признаки позы по ориентирам MediaPipe.

    Обязательны только голова и плечи. Бёдра нужны лишь для наклона корпуса,
    поэтому за столом (когда их не видно) всё остальное продолжает работать.
    Масштаб — ширина плеч: она не зависит от расстояния до камеры.
    """

    def vis(i):
        v = getattr(lms[i], "visibility", None)
        return 1.0 if v is None else float(v)

    for i in (0, 7, 8, 11, 12):
        if vis(i) < 0.4:
            return None

    def p(i):
        lm = lms[i]
        return np.array([lm.x * w, lm.y * h], dtype=np.float64)

    nose, l_ear, r_ear = p(0), p(7), p(8)
    l_sh, r_sh = p(11), p(12)

    sh = (l_sh + r_sh) / 2.0
    ear = (l_ear + r_ear) / 2.0

    sh_w = float(np.linalg.norm(l_sh - r_sh))
    ear_d = float(np.linalg.norm(l_ear - r_ear))
    if sh_w < 1e-3:
        return None

    feats = {
        # насколько голова выше линии плеч (падает при сутулости)
        "head_drop": float((sh[1] - nose[1]) / sh_w),
        # размер головы в кадре (растёт, когда человек приближается к экрану)
        "head_size": ear_d / float(w),
        # перекос плеч
        "tilt": abs(l_sh[1] - r_sh[1]) / sh_w,
        # наклон головы вбок
        "head_side": abs(ear[0] - sh[0]) / sh_w,
    }

    # Наклон корпуса считается только если бёдра реально видны.
    if vis(23) >= 0.4 and vis(24) >= 0.4:
        hip = (p(23) + p(24)) / 2.0
        feats["torso_lean"] = float(abs(sh[0] - hip[0]) / sh_w)

    # Глубина (world landmarks, метры) — наклон головы вперёд.
    if world is not None:
        try:
            nw = world[0]
            lsw, rsw = world[11], world[12]
            sh3 = np.array(
                [(lsw.x + rsw.x) / 2.0, (lsw.y + rsw.y) / 2.0, (lsw.z + rsw.z) / 2.0]
            )
            sh_w3 = float(np.linalg.norm(np.array([lsw.x, lsw.y, lsw.z]) -
                                         np.array([rsw.x, rsw.y, rsw.z])))
            if sh_w3 > 1e-4:
                feats["forward"] = float(abs(nw.z - sh3[2]) / sh_w3)
        except (IndexError, AttributeError):
            pass

    return feats


def smooth(prev, cur, alpha=0.25):
    if prev is None:
        return dict(cur)
    out = {}
    for k, v in cur.items():
        if v is None:
            if k in prev:
                out[k] = prev[k]
            continue
        if k in prev and prev[k] is not None:
            out[k] = prev[k] + alpha * (v - prev[k])
        else:
            out[k] = v
    for k, v in prev.items():
        out.setdefault(k, v)
    return out


def evaluate(cur, base, th):
    """Возвращает список нарушений: [{'msg': ..., 'severity': 0..1}]."""
    out = []

    def add(dev, key, msg):
        limit = float(th.get(key, 0.0) or 0.0)
        if limit <= 0 or dev <= limit:
            return
        ratio = dev / limit
        out.append({"msg": msg, "severity": min(1.0, 0.4 + (ratio - 1.0) * 0.6)})

    if "head_drop" in cur and "head_drop" in base:
        add(base["head_drop"] - cur["head_drop"], "head_drop",
            "Голова опущена — поднимите подбородок")

    if cur.get("forward") is not None and base.get("forward") is not None:
        add(abs(cur["forward"] - base["forward"]), "forward",
            "Наклон вперёд — откиньтесь на спинку")

    if base.get("head_size"):
        add(cur["head_size"] / base["head_size"] - 1.0, "head_size",
            "Слишком близко к экрану — отодвиньтесь")

    if "tilt" in cur and "tilt" in base:
        add(cur["tilt"] - base["tilt"], "tilt",
            "Плечи перекошены — выровняйте их")

    if "torso_lean" in cur and "torso_lean" in base:
        add(cur["torso_lean"] - base["torso_lean"], "torso_lean",
            "Корпус наклонён — сядьте ровно")

    if "head_side" in cur and "head_side" in base:
        add(cur["head_side"] - base["head_side"], "head_side",
            "Голова наклонена вбок — держите её прямо")

    out.sort(key=lambda x: -x["severity"])
    return out


# --------------------------------------------------------------------------
# Поток чтения камеры
# --------------------------------------------------------------------------

class CameraStream:
    """Читает кадры в отдельном потоке: зависание камеры не блокирует монитор."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.cap = None
        self.frame = None
        self.seq = 0
        self.updated = 0.0
        self.thread = None
        self.fail_count = 0

    def start(self):
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, name="camera", daemon=True)
        self.thread.start()

    def _open(self):
        idx = int(self.cfg.get("camera_index", 0))
        cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(idx)
        if cap.isOpened():
            # MJPG обязателен: YUY2 на USB 2.0 отдаёт ~1 кадр/с и подвисает.
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            cap.set(cv2.CAP_PROP_FPS, 15)
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 320)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 240)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap

    def _run(self):
        cap = self._open()
        with self.lock:
            self.cap = cap
        if not cap.isOpened():
            logging.error("Камера не открылась")
            return
        while not self.stop_event.is_set():
            ok, frame = cap.read()
            if self.stop_event.is_set():
                break
            if ok and frame is not None:
                with self.lock:
                    self.frame = frame
                    self.seq += 1
                    self.updated = time.time()
                self.fail_count = 0
            else:
                self.fail_count += 1
                time.sleep(0.05)
        cap.release()

    def latest(self):
        with self.lock:
            return self.frame, self.seq, self.updated

    def stop(self):
        self.stop_event.set()
        with self.lock:
            cap = self.cap
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass
        if self.thread is not None:
            self.thread.join(timeout=2.0)

    def restart(self):
        logging.warning("Перезапуск камеры")
        self.stop()
        with self.lock:
            self.frame = None
            self.seq = 0
            self.updated = 0.0
            self.cap = None
        self.start()


# --------------------------------------------------------------------------
# Монитор камеры (фоновый поток)
# --------------------------------------------------------------------------

class Monitor(threading.Thread):
    def __init__(self, app):
        super().__init__(name="monitor", daemon=True)
        self.app = app
        self.cfg = app.cfg
        self.lock = threading.Lock()
        self.state = {
            "status": "starting",
            "reasons": [],
            "score": 0.0,
            "frame": None,
            "features": None,
            "calib": None,
        }
        self.alerts = queue.Queue()
        self.stop_event = threading.Event()
        self.paused_until = 0.0
        self._calib_req = 0.0
        self.baseline = self.cfg.get("baseline")

    # --- управление ------------------------------------------------------
    def request_calibration(self):
        self._calib_req = time.time()

    def set_paused(self, minutes):
        self.paused_until = time.time() + float(minutes) * 60.0

    def is_paused(self):
        return time.time() < self.paused_until

    def publish(self, **kw):
        with self.lock:
            self.state.update(kw)

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    # --- основной цикл ---------------------------------------------------
    def run(self):
        try:
            self._loop()
        except Exception:
            logging.exception("Монитор упал")
            self.publish(status="error")

    def _loop(self):
        fps = max(1.0, float(self.cfg.get("process_fps", 3)))
        frame_dt = 1.0 / fps
        alpha = 1.0 - math.exp(-frame_dt / 0.7)

        # Читаем модель в память: MediaPipe не открывает пути с кириллицей.
        with open(MODEL_PATH, "rb") as f:
            model_bytes = f.read()
        base_options = mp_python.BaseOptions(model_asset_buffer=model_bytes)
        options = vision.PoseLandmarkerOptions(
            base_options=base_options,
            running_mode=vision.RunningMode.VIDEO,
            num_poses=1,
            min_pose_detection_confidence=0.5,
            min_pose_presence_confidence=0.5,
            min_tracking_confidence=0.5,
            output_segmentation_masks=False,
        )
        landmarker = vision.PoseLandmarker.create_from_options(options)

        cam = CameraStream(self.cfg)
        cam.start()
        last_seq = 0
        last_progress = time.time()
        t0 = time.perf_counter()
        last_ts = 0
        ema = None
        bad_since = None
        last_alert = 0.0
        lost_since = None
        calib_pending = False
        calib_start = None
        calib_samples = []
        grace_until = 0.0

        border_colors = {
            "good": (80, 220, 140),
            "bad": (60, 60, 240),
            "calibrating": (40, 200, 250),
            "no_person": (150, 150, 150),
            "paused": (120, 120, 130),
            "no_baseline": (40, 200, 250),
            "error": (60, 60, 240),
        }

        try:
            while not self.stop_event.is_set():
                loop_start = time.perf_counter()

                if self._calib_req:
                    calib_pending = True
                    calib_start = None
                    calib_samples = []
                    self._calib_req = 0.0
                    self.publish(status="calibrating")

                frame, seq, _ = cam.latest()
                if seq == last_seq:
                    if time.time() - last_progress > 6.0:
                        # Камера подвисла — перезапускаем захват.
                        cam.restart()
                        last_progress = time.time()
                    self.publish(status="error")
                    time.sleep(0.2)
                    continue
                last_seq = seq
                last_progress = time.time()
                if frame is None:
                    self.publish(status="error")
                    time.sleep(0.2)
                    continue

                frame = cv2.flip(frame, 1)
                h, w = frame.shape[:2]

                rgb = np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                ts = int((time.perf_counter() - t0) * 1000)
                if ts <= last_ts:
                    ts = last_ts + 1
                last_ts = ts
                mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                result = landmarker.detect_for_video(mp_img, ts)

                lms = result.pose_landmarks[0] if result.pose_landmarks else None
                world = result.pose_world_landmarks[0] if result.pose_world_landmarks else None

                now = time.time()
                paused = now < self.paused_until
                status = "starting"
                feats = None

                if lms is None:
                    if lost_since is None:
                        lost_since = now
                    if now - lost_since >= 2.0:
                        status = "paused" if paused else "no_person"
                    else:
                        status = "paused" if paused else "starting"
                    bad_since = None
                else:
                    lost_since = None
                    feats = extract_features(lms, w, h, world)
                    if feats is not None:
                        ema = smooth(ema, feats, alpha)

                    if calib_pending:
                        if feats is not None:
                            if calib_start is None:
                                calib_start = now
                            calib_samples.append(feats)
                        if calib_start is not None:
                            elapsed = now - calib_start
                            total = float(self.cfg.get("calibration_seconds", 3.0))
                            if elapsed >= total and len(calib_samples) >= 8:
                                new_base = {}
                                for k in FEATURE_KEYS:
                                    vals = [s[k] for s in calib_samples if s.get(k) is not None]
                                    if vals:
                                        new_base[k] = float(np.median(vals))
                                if new_base:
                                    self.baseline = new_base
                                    ema = None
                                    self.app.persist_baseline(new_base)
                                    logging.info("Калибровка: %s", new_base)
                                calib_pending = False
                                calib_start = None
                                status = "good"
                                bad_since = None
                                grace_until = now + 10.0
                            else:
                                status = "calibrating"
                                self.publish(calib={"elapsed": elapsed, "total": total})
                        else:
                            status = "calibrating"
                            self.publish(calib={"elapsed": 0.0,
                                                "total": float(self.cfg.get("calibration_seconds", 3.0))})
                    elif feats is not None and ema is not None:
                        if paused:
                            status = "paused"
                        elif self.baseline is None:
                            status = "no_baseline"
                        else:
                            violations = evaluate(ema, self.baseline, self.cfg["thresholds"])
                            score = violations[0]["severity"] if violations else 0.0
                            if violations:
                                status = "bad"
                                if bad_since is None:
                                    bad_since = now
                                if (
                                    now >= grace_until
                                    and now - bad_since >= float(self.cfg.get("bad_seconds", 8.0))
                                    and now - last_alert
                                    >= float(self.cfg.get("alert_cooldown_seconds", 90.0))
                                ):
                                    last_alert = now
                                    self.alerts.put([v["msg"] for v in violations[:2]])
                            else:
                                status = "good"
                                bad_since = None
                            self.publish(
                                reasons=[v["msg"] for v in violations],
                                score=score,
                                features=dict(ema),
                            )
                    else:
                        status = "paused" if paused else "no_person"

                color = border_colors.get(status, (200, 200, 200))
                cv2.rectangle(frame, (0, 0), (w - 1, h - 1), color, 6)
                if lms is not None:
                    for i in (0, 7, 8, 11, 12, 23, 24):
                        cx = int(lms[i].x * w)
                        cy = int(lms[i].y * h)
                        cv2.circle(frame, (cx, cy), 4, (255, 255, 255), -1, lineType=cv2.LINE_AA)

                self.publish(status=status, frame=frame)

                elapsed_loop = time.perf_counter() - loop_start
                if elapsed_loop < frame_dt:
                    time.sleep(frame_dt - elapsed_loop)
        finally:
            cam.stop()
            try:
                landmarker.close()
            except Exception:
                pass


# --------------------------------------------------------------------------
# Виджеты
# --------------------------------------------------------------------------

class RoundedButton(tk.Canvas):
    def __init__(self, master, text, command=None, width=158, height=42, radius=12,
                 fill=ACCENT, fg="#ffffff", bg=BG, font=("Segoe UI", 10, "bold")):
        super().__init__(master, width=width, height=height, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._command = command
        self._fill = fill
        self._hover = blend(fill, "#ffffff", 0.14)
        self._shape = rounded_rect(self, 1, 1, width - 1, height - 1, radius,
                                   fill=fill, outline="")
        self.create_text(width / 2, height / 2, text=text, fill=fg, font=font)
        self.bind("<Enter>", lambda e: self.itemconfigure(self._shape, fill=self._hover))
        self.bind("<Leave>", lambda e: self.itemconfigure(self._shape, fill=self._fill))
        self.bind("<Button-1>", self._click)

    def _click(self, _event):
        if self._command:
            self._command()


# --------------------------------------------------------------------------
# Всплывающее уведомление (правый нижний угол)
# --------------------------------------------------------------------------

class AlertPopup:
    def __init__(self, app):
        self.app = app
        self.win = None
        self.canvas = None
        self._title_id = None
        self._text_id = None
        self._progress_end = 0.0
        self._progress_total = 1.0
        self._progress_job = None
        self._fade_job = None

    def show(self, title, text):
        if self.win is not None and self.win.winfo_exists():
            self.canvas.itemconfigure(self._title_id, text=title)
            self.canvas.itemconfigure(self._text_id, text=text)
            self.win.lift()
            self._restart_progress()
            return

        w, h = 400, 176
        left, top, right, bottom = work_area()
        x = right - w - 16
        y_end = bottom - h - 12
        y_start = bottom + 10

        win = tk.Toplevel(self.app.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-alpha", 0.0)
        transparent = "#010203"
        try:
            win.attributes("-transparentcolor", transparent)
            bg = transparent
        except tk.TclError:
            bg = BG
        win.configure(bg=bg)
        win.geometry(f"{w}x{h}+{x}+{y_start}")
        self.win = win

        canvas = tk.Canvas(win, width=w, height=h, bg=bg, highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        self.canvas = canvas

        rounded_rect(canvas, 2, 2, w - 2, h - 2, 18, fill=PANEL, outline="#2a3654", width=1)
        draw_spine(canvas, 34, 28, 46, ACCENT, width=6)

        self._title_id = canvas.create_text(
            66, 32, text=title, anchor="w", fill=TEXT,
            font=("Segoe UI", 13, "bold"))
        self._text_id = canvas.create_text(
            66, 56, text=text, anchor="nw", fill="#b9c3da",
            font=("Segoe UI", 10), width=306)

        self._button(canvas, 24, 122, 102, 34, "Исправил", ACCENT, "#ffffff", self.close)
        self._button(canvas, 134, 122, 124, 34, "Пауза 15 мин", PANEL2, TEXT, self._pause_15)

        canvas.create_text(w - 24, 22, text="×", fill=MUTED,
                           font=("Segoe UI", 14), tags="close")
        canvas.tag_bind("close", "<Button-1>", lambda e: self.close())

        # фон полоски прогресса
        rounded_rect(canvas, 22, 166, w - 22, 169, 1.5, fill="#1e2947", outline="")

        self._animate_in(w, h, x, y_start, y_end, 0, 14)
        self._restart_progress()

    def _button(self, canvas, x, y, w, h, text, fill, fg, command):
        shape = rounded_rect(canvas, x, y, x + w, y + h, 10, fill=fill, outline="")
        label = canvas.create_text(x + w / 2, y + h / 2, text=text, fill=fg,
                                   font=("Segoe UI", 9, "bold"))
        hover = blend(fill, "#ffffff", 0.14)
        for item in (shape, label):
            canvas.tag_bind(item, "<Button-1>", lambda e, c=command: c())
            canvas.tag_bind(item, "<Enter>", lambda e: canvas.itemconfigure(shape, fill=hover))
            canvas.tag_bind(item, "<Leave>", lambda e: canvas.itemconfigure(shape, fill=fill))

    def _animate_in(self, w, h, x, y0, y1, step, steps):
        win = self.win
        if win is None or not win.winfo_exists():
            return
        t = (step + 1) / steps
        ease = 1.0 - (1.0 - t) ** 3
        y = int(y0 + (y1 - y0) * ease)
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.attributes("-alpha", min(1.0, t * 1.5))
        if step + 1 < steps:
            win.after(16, lambda: self._animate_in(w, h, x, y0, y1, step + 1, steps))

    # --- прогресс автозакрытия ------------------------------------------
    def _restart_progress(self):
        if self._progress_job is not None:
            try:
                self.app.root.after_cancel(self._progress_job)
            except Exception:
                pass
            self._progress_job = None
        secs = float(self.app.cfg.get("alert_auto_hide_seconds", 20))
        self._progress_total = max(1.0, secs)
        self._progress_end = time.time() + self._progress_total
        self._tick_progress()

    def _tick_progress(self):
        win = self.win
        if win is None or not win.winfo_exists():
            return
        left = self._progress_end - time.time()
        frac = max(0.0, left / self._progress_total)
        self._draw_progress(frac)
        if left <= 0:
            self.close()
            return
        self._progress_job = win.after(50, self._tick_progress)

    def _draw_progress(self, frac):
        c = self.canvas
        if c is None:
            return
        c.delete("progress")
        width = 356 * frac
        if width > 2:
            rounded_rect(c, 22, 166, 22 + width, 169, 1.5,
                         fill=ACCENT_SOFT, outline="", tags="progress")

    def _pause_15(self):
        self.app.pause(15)
        self.close()

    def close(self):
        win = self.win
        if win is None or not win.winfo_exists():
            return
        for job in (self._progress_job, self._fade_job):
            if job is not None:
                try:
                    self.app.root.after_cancel(job)
                except Exception:
                    pass
        self._progress_job = None
        self._fade_job = None
        self._fade_out(win, 0, 8)

    def _fade_out(self, win, step, steps):
        if not win.winfo_exists():
            self.win = None
            self.canvas = None
            return
        alpha = 1.0 - (step + 1) / steps
        if alpha <= 0:
            win.destroy()
            self.win = None
            self.canvas = None
            return
        win.attributes("-alpha", alpha)
        self._fade_job = win.after(18, lambda: self._fade_out(win, step + 1, steps))


# --------------------------------------------------------------------------
# Приложение
# --------------------------------------------------------------------------

class App:
    def __init__(self, cfg, config_path):
        self.cfg = cfg
        self.config_path = config_path
        self.preview_visible = False
        self._last_status = None
        self._tick = 0
        self._photo = None
        self.cmd_queue = queue.Queue()

        # статистика сессии
        self._session_start = time.time()
        self._last_state_time = time.time()
        self._good_time = 0.0
        self._bad_time = 0.0
        self._alerts = 0

        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.configure(bg=BG)
        self.root.geometry("560x760")
        self.root.minsize(560, 760)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)

        try:
            self._window_icon = ImageTk.PhotoImage(make_tray_image(ACCENT, 64))
            self.root.iconphoto(True, self._window_icon)
        except Exception:
            self._window_icon = None

        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        wx = max(0, (sw - 560) // 2)
        wy = max(0, (sh - 760) // 3)
        self.root.geometry(f"560x760+{wx}+{wy}")

        self._build_ui()
        self.monitor = Monitor(self)
        self.popup = AlertPopup(self)

        self._build_tray()
        self.monitor.start()

        self.preview_visible = True
        self.root.after(150, self._poll)

    # --- UI --------------------------------------------------------------
    def _build_ui(self):
        # шапка с градиентом
        self.header = tk.Canvas(self.root, width=560, height=74, bg=BG,
                                highlightthickness=0, bd=0)
        self.header.pack(fill="x")
        draw_gradient(self.header, 560, 74, "#141f3d", BG)
        draw_spine(self.header, 40, 18, 40, ACCENT, width=6)
        self.header.create_text(66, 27, text=APP_NAME, anchor="w", fill=TEXT,
                                font=("Segoe UI", 19, "bold"))
        self.header.create_text(67, 50, text="контроль осанки", anchor="w",
                                fill=MUTED, font=("Segoe UI", 9))
        self._autostart_id = self.header.create_text(
            536, 28, text="", anchor="e", fill=MUTED, font=("Segoe UI", 9))
        self._update_autostart_label()

        # карточка статуса
        self.status_canvas = tk.Canvas(self.root, width=500, height=88, bg=BG,
                                       highlightthickness=0, bd=0)
        self.status_canvas.pack(pady=(12, 0))
        rounded_rect(self.status_canvas, 2, 2, 498, 86, 16, fill=PANEL, outline="")
        self._dot = self.status_canvas.create_oval(24, 24, 34, 34, fill=MUTED, outline="")
        self._status_text = self.status_canvas.create_text(
            44, 29, text="Запуск…", anchor="w", fill=MUTED,
            font=("Segoe UI", 13, "bold"))
        self._status_hint = self.status_canvas.create_text(
            476, 29, text="", anchor="e", fill=MUTED, font=("Segoe UI", 9))
        rounded_rect(self.status_canvas, 24, 60, 476, 68, 4, fill=PANEL2, outline="")

        # причина / подсказка
        self.reasons_label = tk.Label(
            self.root, text="", font=("Segoe UI", 9), fg=MUTED, bg=BG,
            wraplength=500, justify="left", anchor="w", height=2,
        )
        self.reasons_label.pack(fill="x", padx=30, pady=(6, 0))

        # видео
        self.video = tk.Label(self.root, bg="#000000", bd=0,
                              highlightthickness=2, highlightbackground=PANEL2)
        self.video.pack(pady=(10, 0))

        # статистика
        stats = tk.Frame(self.root, bg=BG)
        stats.pack(pady=(12, 0))
        self._stat_percent = self._make_stat(stats, "в норме за сессию", 0)
        self._stat_alerts = self._make_stat(stats, "напоминаний", 1)
        self._stat_time = self._make_stat(stats, "за компьютером", 2)

        # кнопки
        buttons = tk.Frame(self.root, bg=BG)
        buttons.pack(pady=(14, 0))
        RoundedButton(buttons, "Калибровать", self.start_calibration,
                      fill=ACCENT, fg="#ffffff").pack(side="left")
        RoundedButton(buttons, "Пауза 30 мин", lambda: self.pause(30),
                      fill=PANEL2, fg=TEXT).pack(side="left", padx=(12, 0))
        RoundedButton(buttons, "Скрыть в трей", self.hide,
                      fill=PANEL2, fg=TEXT).pack(side="left", padx=(12, 0))

        self.hint = tk.Label(
            self.root,
            text="Сядьте ровно, смотрите в камеру и нажмите «Калибровать».",
            font=("Segoe UI", 9), fg=MUTED, bg=BG,
        )
        self.hint.pack(pady=(12, 0))

    def _make_stat(self, parent, caption, index):
        canvas = tk.Canvas(parent, width=158, height=62, bg=BG,
                           highlightthickness=0, bd=0)
        canvas.pack(side="left", padx=(0 if index == 0 else 13, 0))
        rounded_rect(canvas, 1, 1, 157, 61, 12, fill=PANEL, outline="")
        value = canvas.create_text(16, 24, text="—", anchor="w", fill=TEXT,
                                   font=("Segoe UI", 15, "bold"))
        canvas.create_text(16, 45, text=caption, anchor="w", fill=MUTED,
                           font=("Segoe UI", 8))
        return canvas, value

    def _update_autostart_label(self):
        try:
            on = is_autostart_enabled()
            self.header.itemconfigure(
                self._autostart_id,
                text="Автозапуск: вкл" if on else "Автозапуск: выкл",
            )
        except Exception:
            pass

    # --- трей ------------------------------------------------------------
    def _build_tray(self):
        def put(fn):
            self.cmd_queue.put(fn)

        menu = pystray.Menu(
            pystray.MenuItem("Открыть SmartSpine", lambda: put(self.show_window), default=True),
            pystray.MenuItem("Калибровать заново", lambda: put(self.start_calibration)),
            pystray.MenuItem("Тестовое уведомление", lambda: put(self.show_test_alert)),
            pystray.MenuItem(
                "Пауза 30 минут",
                lambda: put(self.toggle_pause),
                checked=lambda item: self.monitor.is_paused(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Автозапуск с Windows",
                lambda: put(self.toggle_autostart),
                checked=lambda item: is_autostart_enabled(),
            ),
            pystray.MenuItem("Открыть config.json", lambda: put(self.open_config)),
            pystray.MenuItem("Выход", lambda: put(self.quit)),
        )
        self.icon = pystray.Icon(APP_ID, make_tray_image("#6b7690"), APP_NAME, menu)
        threading.Thread(target=self.icon.run, name="tray", daemon=True).start()

    def _set_tray(self, status):
        if self._last_status == status:
            return
        self._last_status = status
        color = {
            "good": GOOD,
            "bad": BAD,
            "calibrating": WARN,
            "no_baseline": WARN,
            "error": BAD,
        }.get(status, "#6b7690")
        text = STATUS_MAP.get(status, ("SmartSpine", ""))[0]
        try:
            self.icon.icon = make_tray_image(color)
            self.icon.title = f"{APP_NAME} — {text}"
        except Exception:
            pass

    # --- команды ---------------------------------------------------------
    def start_calibration(self):
        self.show_window()
        self.monitor.request_calibration()
        self.hint.configure(text="Калибровка: сидите ровно и не двигайтесь 3 секунды.")

    def pause(self, minutes):
        self.monitor.set_paused(minutes)
        try:
            self.icon.update_menu()
        except Exception:
            pass
        self.hint.configure(text=f"Пауза на {minutes} мин. Напоминания отключены.")

    def toggle_pause(self):
        if self.monitor.is_paused():
            self.monitor.paused_until = 0.0
            self.hint.configure(text="Пауза снята — контроль снова включён.")
        else:
            self.pause(int(self.cfg.get("pause_minutes", 30)))

    def toggle_autostart(self):
        try:
            set_autostart(not is_autostart_enabled())
            self._update_autostart_label()
            self.icon.update_menu()
        except Exception:
            logging.exception("Не удалось изменить автозапуск")

    def open_config(self):
        try:
            os.startfile(CONFIG_PATH)
        except Exception:
            logging.exception("Не удалось открыть config.json")

    def persist_baseline(self, base):
        self.cfg["baseline"] = base
        try:
            save_config(self.cfg)
        except Exception:
            logging.exception("Не удалось сохранить калибровку")

    def hide(self):
        self.preview_visible = False
        self.root.withdraw()

    def show_window(self):
        self.preview_visible = True
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(300, lambda: self.root.attributes("-topmost", False))

    def quit(self):
        self.monitor.stop_event.set()
        try:
            self.icon.stop()
        except Exception:
            pass
        self.root.after(200, self.root.destroy)

    # --- обновление интерфейса -------------------------------------------
    def _poll(self):
        try:
            while True:
                self.cmd_queue.get_nowait()()
        except queue.Empty:
            pass

        snap = self.monitor.snapshot()
        self._apply_state(snap)

        self._tick += 1
        if self._tick % 40 == 0:
            self._update_autostart_label()

        try:
            reasons = self.monitor.alerts.get_nowait()
            self._show_alert(reasons)
        except queue.Empty:
            pass

        self.root.after(120, self._poll)

    def _apply_state(self, snap):
        status = snap.get("status", "starting")
        text, color = STATUS_MAP.get(status, ("…", MUTED))

        now = time.time()
        dt = now - self._last_state_time
        self._last_state_time = now
        if status == "good":
            self._good_time += dt
        elif status == "bad":
            self._bad_time += dt

        if status == "calibrating" and snap.get("calib"):
            c = snap["calib"]
            left = max(0.0, c["total"] - c["elapsed"])
            text = f"Калибровка… {left:.1f} с"
        elif status == "paused" and self.monitor.is_paused():
            until = time.strftime("%H:%M", time.localtime(self.monitor.paused_until))
            text = f"Пауза до {until}"

        self._set_status_card(text, color, status, float(snap.get("score") or 0.0))

        reasons = snap.get("reasons") or []
        if status == "bad" and reasons:
            self.reasons_label.configure(text=" · ".join(reasons[:2]), fg="#fca5a5")
        elif status == "no_baseline":
            self.reasons_label.configure(
                text="Сядьте ровно и нажмите «Калибровать» — это займёт 3 секунды.",
                fg=WARN,
            )
        elif status == "no_person":
            self.reasons_label.configure(
                text="В кадре никого нет — напоминания приостановлены.", fg=MUTED)
        elif status == "error":
            self.reasons_label.configure(
                text="Не удалось открыть камеру. Проверьте, что она не занята другим приложением.",
                fg="#fca5a5",
            )
        else:
            self.reasons_label.configure(text="", fg=MUTED)

        self._update_stats()

        frame = snap.get("frame")
        if self.preview_visible and frame is not None:
            try:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                img = Image.fromarray(rgb).resize((480, 360), Image.BILINEAR)
                self._photo = ImageTk.PhotoImage(img)
                self.video.configure(image=self._photo)
            except Exception:
                logging.exception("Не удалось показать кадр")

        self._set_tray(status)

    def _set_status_card(self, text, color, status, score):
        c = self.status_canvas
        c.itemconfigure(self._dot, fill=color)
        c.itemconfigure(self._status_text, text=text, fill=color)

        if status == "bad":
            quality = max(0.05, 1.0 - score)
            bar_color = BAD
        elif status == "good":
            quality = 1.0
            bar_color = GOOD
        elif status in ("calibrating", "no_baseline"):
            quality = 0.35
            bar_color = WARN
        else:
            quality = 0.0
            bar_color = MUTED

        c.delete("meter")
        if quality > 0.02:
            rounded_rect(c, 24, 60, 24 + 452 * quality, 68, 4,
                         fill=bar_color, outline="", tags="meter")

    def _update_stats(self):
        total = self._good_time + self._bad_time
        if total < 1.0:
            percent = "—"
        else:
            percent = f"{int(round(self._good_time / total * 100))}%"
        self._stat_percent[0].itemconfigure(self._stat_percent[1], text=percent)
        self._stat_alerts[0].itemconfigure(self._stat_alerts[1], text=str(self._alerts))

        secs = int(time.time() - self._session_start)
        if secs < 60:
            uptime = f"{secs}с"
        else:
            hours, mins = divmod(secs // 60, 60)
            uptime = f"{hours}ч {mins:02d}м" if hours else f"{mins}м"
        self._stat_time[0].itemconfigure(self._stat_time[1], text=uptime)

    def _show_alert(self, reasons, title="Исправьте осанку", is_test=False):
        if self.monitor.is_paused():
            return
        logging.info("Уведомление: %s", "; ".join(reasons))
        if not is_test:
            self._alerts += 1
        if self.cfg.get("sound", True):
            try:
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            except Exception:
                pass
        text = "\n".join(reasons) if reasons else "Сядьте ровнее и поднимите голову."
        self.popup.show(title, text)

    def show_test_alert(self):
        self._show_alert(
            ["Это тестовое уведомление — всё работает.",
             "Сядьте ровно и нажмите «Калибровать», если ещё не делали этого."],
            title="SmartSpine",
            is_test=True,
        )

    def run(self):
        self.root.mainloop()


# --------------------------------------------------------------------------
# Точка входа
# --------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="SmartSpine")
    parser.add_argument("--autostart", action="store_true", help="запуск вместе с Windows")
    parser.add_argument("--install-autostart", action="store_true")
    parser.add_argument("--remove-autostart", action="store_true")
    args = parser.parse_args()

    setup_logging()

    if args.install_autostart:
        set_autostart(True)
        print("Автозапуск включён:", autostart_command())
        return
    if args.remove_autostart:
        set_autostart(False)
        print("Автозапуск выключен")
        return

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

    if not ensure_single_instance():
        logging.info("Приложение уже запущено")
        try:
            root = tk.Tk()
            root.withdraw()
            from tkinter import messagebox

            messagebox.showinfo(APP_NAME, "SmartSpine уже запущен — ищите иконку в трее.")
            root.destroy()
        except Exception:
            pass
        return

    cfg = load_config()

    logging.info("Запуск SmartSpine (python %s, autostart=%s)",
                 sys.version.split()[0], args.autostart)

    try:
        app = App(cfg, CONFIG_PATH)
    except Exception:
        logging.exception("Не удалось запустить приложение")
        try:
            from tkinter import messagebox

            root = tk.Tk()
            root.withdraw()
            messagebox.showerror(
                APP_NAME,
                "Не удалось запустить приложение.\nПодробности: logs\\smartspine.log",
            )
            root.destroy()
        except Exception:
            pass
        return

    if args.autostart and cfg.get("baseline"):
        app.hide()

    app.run()


if __name__ == "__main__":
    main()
