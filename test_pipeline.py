#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Быстрая проверка: камера + MediaPipe + признаки позы.

Использует тот же алгоритм, что и приложение. Запуск:
    python test_pipeline.py
"""

import os
import time

import cv2
import numpy as np

import mediapipe as mp
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision

import smartspine as pg

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(BASE_DIR, "models", "pose_landmarker_lite.task")


def main():
    with open(MODEL_PATH, "rb") as f:
        model_bytes = f.read()

    landmarker = vision.PoseLandmarker.create_from_options(
        vision.PoseLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_buffer=model_bytes),
            running_mode=vision.RunningMode.VIDEO,
            num_poses=1,
        )
    )

    cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(0)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FPS, 30)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 320)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 240)
    cap.set(cv2.CAP_PROP_FPS, 15)

    print("Смотрите в камеру, сядьте ровно. Сбор 5 секунд...", flush=True)
    t0 = time.perf_counter()
    last_ts = 0
    samples = []
    frames = 0
    detected = 0

    while time.perf_counter() - t0 < 5.0:
        ok, frame = cap.read()
        if not ok:
            print("Нет кадра с камеры", flush=True)
            break
        frames += 1
        frame = cv2.flip(frame, 1)
        h, w = frame.shape[:2]
        rgb = np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        ts = int((time.perf_counter() - t0) * 1000)
        if ts <= last_ts:
            ts = last_ts + 1
        last_ts = ts
        result = landmarker.detect_for_video(
            mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), ts
        )
        if result.pose_landmarks:
            detected += 1
            f = pg.extract_features(
                result.pose_landmarks[0],
                w,
                h,
                result.pose_world_landmarks[0] if result.pose_world_landmarks else None,
            )
            if f:
                samples.append(f)
        time.sleep(0.12)

    cap.release()
    landmarker.close()

    print(f"Кадров: {frames}, найдена поза: {detected}", flush=True)
    if not samples:
        print("Человек не обнаружен. Проверьте камеру/свет и попробуйте снова.", flush=True)
        return
    keys = sorted({k for s in samples for k in s})
    print("Средние значения признаков (база для калибровки):", flush=True)
    for k in keys:
        vals = [s[k] for s in samples if k in s]
        print(f"  {k:12s} = {np.median(vals):.4f}   (n={len(vals)})", flush=True)
    print("OK", flush=True)


if __name__ == "__main__":
    main()
