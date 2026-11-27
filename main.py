#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ctypes
import shutil
import sys
import time
from pathlib import Path
import os
os.environ["OPENCV_LOG_LEVEL"] = "SILENT"
import cv2
import numpy as np

# Silenciar ruido C++ de OpenCV al sondear dispositivos
try:
    cv2.setLogLevel(0)
except AttributeError:
    pass

DEFAULT_CHARS = " .:-=+*#%@"

TINTS_BGR: dict[str, tuple[int, int, int]] = {
    "white": (255, 255, 255),
    "green": (70, 255, 70),
    "amber": (0, 191, 255),
    "cyan": (255, 255, 0),
}

TINTS_ANSI: dict[str, bytes] = {
    "white": b"\x1b[97m",
    "green": b"\x1b[92m",
    "amber": b"\x1b[93m",
    "cyan": b"\x1b[96m",
}


class SyntheticSource:
    """Generador local 100% RAM (esfera 3D iluminada + ondas) para pruebas sin cámara."""

    def __init__(self, w: int = 320, h: int = 240) -> None:
        self.t0 = time.perf_counter()
        y, x = np.mgrid[0:h, 0:w].astype(np.float32)
        self.x = (x / w) * 2.0 - 1.0
        self.y = ((y / h) * 2.0 - 1.0) * (h / w)

    def read(self) -> tuple[bool, np.ndarray]:
        t = time.perf_counter() - self.t0
        cx = 0.48 * np.sin(t * 1.4)
        cy = 0.25 * np.cos(t * 1.9)
        dx = self.x - cx
        dy = self.y - cy
        r2 = dx * dx + dy * dy
        rad = 0.42

        bg = 0.5 + 0.5 * np.sin(self.x * 4.5 + t * 2.2) * np.cos(self.y * 4.5 - t * 1.6)
        val = bg * 0.30

        mask = r2 < (rad * rad)
        nz = np.sqrt(np.maximum(0.0, rad * rad - r2)) / rad
        light = np.clip((dx / rad) * -0.5 + (dy / rad) * -0.5 + nz * 0.8, 0.04, 1.0)
        val = np.where(mask, light, val)

        b = np.clip(val * 255.0, 0, 255).astype(np.uint8)
        g = np.clip(val * (170.0 + 85.0 * np.sin(t * 1.1)), 0, 255).astype(np.uint8)
        r = np.clip(val * (170.0 + 85.0 * np.cos(t * 0.9)), 0, 255).astype(np.uint8)
        return True, np.dstack((b, g, r))

    def release(self) -> None:
        pass


def enable_windows_ansi() -> None:
    if sys.platform != "win32":
        return
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.GetStdHandle(-11)
    mode = ctypes.c_ulong()
    if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        kernel32.SetConsoleMode(handle, mode.value | 0x0004)


def parse_backend(name: str) -> int:
    if name == "dshow":
        return cv2.CAP_DSHOW
    if name == "msmf":
        return cv2.CAP_MSMF
    return cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY


def list_cameras(max_index: int = 8, backend_name: str = "auto") -> None:
    backend = parse_backend(backend_name)
    print(f"Buscando cámaras (backend={backend_name})...")
    found = False
    for idx in range(max_index):
        cap = cv2.VideoCapture(idx, backend)
        if cap.isOpened():
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            fps = cap.get(cv2.CAP_PROP_FPS)
            ret, _ = cap.read()
            estado = "OK" if ret else "Sin señal / dispositivo virtual vacío"
            print(f"  [{idx}] {w}x{h} @ {fps:.0f} FPS -> {estado}")
            found = True
            cap.release()
    if not found:
        print("  No se detectaron cámaras activas.")


def open_source(
    source_arg: str | None,
    cam_idx: int,
    fps: int,
    req_w: int,
    req_h: int,
    backend_name: str,
) -> tuple[cv2.VideoCapture | SyntheticSource, bool]:
    """Devuelve (fuente, es_archivo_video)."""
    if source_arg is not None:
        if source_arg.lower() == "demo":
            return SyntheticSource(), False
        if not source_arg.isdigit():
            path = Path(source_arg)
            if not path.is_file():
                sys.exit(f"Error: No existe el archivo '{source_arg}'.")
            cap = cv2.VideoCapture(str(path))
            if not cap.isOpened():
                sys.exit(f"Error: No se pudo decodificar '{source_arg}'.")
            return cap, True
        cam_idx = int(source_arg)

    cap = cv2.VideoCapture(cam_idx, parse_backend(backend_name))
    if not cap.isOpened():
        sys.exit(f"Error: No se pudo abrir la cámara [{cam_idx}]. Usa '--source demo' para probar sin cámara.")

    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, req_w)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, req_h)
    cap.set(cv2.CAP_PROP_FPS, fps)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap, False


def read_frame(cap: cv2.VideoCapture | SyntheticSource, is_file: bool) -> tuple[bool, np.ndarray | None]:
    ret, frame = cap.read()
    if not ret and is_file:
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        ret, frame = cap.read()
    return ret, frame


def build_luts(chars: str, invert: bool) -> tuple[np.ndarray, np.ndarray]:
    if invert:
        chars = chars[::-1]
    raw = np.frombuffer(chars.encode("ascii", errors="replace"), dtype=np.uint8)
    idx_lut = ((np.arange(256, dtype=np.uint16) * len(raw)) // 256).astype(np.uint8)
    return raw[idx_lut], idx_lut


def build_font_atlas(chars: str, invert: bool, cell_w: int, cell_h: int) -> np.ndarray:
    if invert:
        chars = chars[::-1]
    atlas = np.zeros((len(chars), cell_h, cell_w), dtype=np.uint8)
    font = cv2.FONT_HERSHEY_PLAIN
    scale = 0.85
    thickness = 1

    for i, ch in enumerate(chars):
        if ch == " ":
            continue
        (tw, th), _ = cv2.getTextSize(ch, font, scale, thickness)
        if tw > cell_w or th > cell_h:
            tmp = np.zeros((max(cell_h, th + 4), max(cell_w, tw + 4)), dtype=np.uint8)
            cv2.putText(tmp, ch, (1, th + 1), font, scale, 255, thickness, cv2.LINE_AA)
            tile = cv2.resize(tmp, (cell_w, cell_h), interpolation=cv2.INTER_AREA)
        else:
            tile = np.zeros((cell_h, cell_w), dtype=np.uint8)
            x = (cell_w - tw) // 2
            y = (cell_h + th) // 2
            cv2.putText(tile, ch, (x, y), font, scale, 255, thickness, cv2.LINE_AA)
        atlas[i] = np.where(tile > 64, 255, 0).astype(np.uint8)
    return atlas


def calc_dims(fw: int, fh: int, max_cols: int, max_rows: int, cell_w: int, cell_h: int) -> tuple[int, int]:
    th = round((max_cols * cell_w * fh) / (fw * cell_h))
    if 1 <= th <= max_rows:
        return max(1, max_cols), th
    tw = round((max_rows * cell_h * fw) / (fh * cell_w))
    return max(1, min(max_cols, tw)), max(1, max_rows)


def render_ascii_bgr(
    gray: np.ndarray,
    bgr: np.ndarray | None,
    atlas: np.ndarray,
    idx_lut: np.ndarray,
    cols: int,
    rows: int,
    out_w: int,
    out_h: int,
    fg_bgr: tuple[int, int, int],
    color_mode: bool,
) -> np.ndarray:
    cell_h, cell_w = atlas.shape[1], atlas.shape[2]
    small_gray = cv2.resize(gray, (cols, rows), interpolation=cv2.INTER_AREA)
    indices = idx_lut[small_gray]
    mask = atlas[indices].swapaxes(1, 2).reshape(rows * cell_h, cols * cell_w)
    rh, rw = mask.shape

    if color_mode and bgr is not None:
        small_bgr = cv2.resize(bgr, (cols, rows), interpolation=cv2.INTER_AREA)
        upscaled = cv2.resize(small_bgr, (rw, rh), interpolation=cv2.INTER_NEAREST)
        rendered = cv2.bitwise_and(upscaled, upscaled, mask=mask)
    elif fg_bgr == (255, 255, 255):
        rendered = cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)
    else:
        rendered = np.zeros((rh, rw, 3), dtype=np.uint8)
        rendered[mask > 0] = fg_bgr

    if rw == out_w and rh == out_h:
        return rendered

    canvas = np.zeros((out_h, out_w, 3), dtype=np.uint8)
    y0 = (out_h - rh) // 2
    x0 = (out_w - rw) // 2
    canvas[y0 : y0 + rh, x0 : x0 + rw] = rendered
    return canvas


def run_terminal(
    args: argparse.Namespace,
    cap: cv2.VideoCapture | SyntheticSource,
    is_file: bool,
    ascii_lut: np.ndarray,
) -> None:
    enable_windows_ansi()
    out = sys.stdout.buffer
    out.write(b"\x1b[2J\x1b[?25l" + TINTS_ANSI[args.tint])
    out.flush()

    prev_dims = (0, 0)
    buf = np.empty(0, dtype=np.uint8)
    interval = 1.0 / args.fps
    frames = 0

    try:
        while True:
            t0 = time.perf_counter()
            ret, frame = read_frame(cap, is_file)
            if not ret or frame is None:
                if frames == 0:
                    sys.stderr.write("\nError: La fuente no entregó frames. Prueba con '--source demo'.\n")
                break
            frames += 1
            if args.mirror:
                frame = cv2.flip(frame, 1)

            fh, fw = frame.shape[:2]
            t_cols, t_rows = shutil.get_terminal_size((80, 24))
            tw, th = calc_dims(fw, fh, t_cols, max(1, t_rows - 1), cell_w=1, cell_h=2)

            if (tw, th) != prev_dims:
                prev_dims = (tw, th)
                buf = np.empty((th, tw + 1), dtype=np.uint8)
                buf[:, -1] = ord("\n")
                out.write(b"\x1b[2J")

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(gray, (tw, th), interpolation=cv2.INTER_AREA)
            buf[:, :-1] = ascii_lut[small]

            out.write(b"\x1b[H" + buf.tobytes())
            out.flush()

            dt = time.perf_counter() - t0
            if dt < interval:
                time.sleep(interval - dt)
    finally:
        out.write(b"\x1b[?25h\x1b[0m\n")
        out.flush()


def run_window(
    args: argparse.Namespace,
    cap: cv2.VideoCapture | SyntheticSource,
    is_file: bool,
    atlas: np.ndarray,
    idx_lut: np.ndarray,
) -> None:
    cell_h, cell_w = atlas.shape[1], atlas.shape[2]
    max_cols = args.width // cell_w
    max_rows = args.height // cell_h
    fg_bgr = TINTS_BGR[args.tint]
    win_name = "ASCII Camera (Q o ESC para salir)"
    cv2.namedWindow(win_name, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(win_name, args.width, args.height)

    interval = 1.0 / args.fps
    frames = 0
    while True:
        t0 = time.perf_counter()
        ret, frame = read_frame(cap, is_file)
        if not ret or frame is None:
            if frames == 0:
                print("Error: La fuente no entregó frames. Prueba con '--source demo'.", file=sys.stderr)
            break
        frames += 1
        if args.mirror:
            frame = cv2.flip(frame, 1)

        fh, fw = frame.shape[:2]
        cols, rows = calc_dims(fw, fh, max_cols, max_rows, cell_w, cell_h)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        out_img = render_ascii_bgr(
            gray,
            frame if args.color else None,
            atlas,
            idx_lut,
            cols,
            rows,
            args.width,
            args.height,
            fg_bgr,
            args.color,
        )
        cv2.imshow(win_name, out_img)

        dt = time.perf_counter() - t0
        wait_ms = max(1, int((interval - dt) * 1000))
        key = cv2.waitKey(wait_ms) & 0xFF
        if key in (27, ord("q"), ord("Q")):
            break
        if cv2.getWindowProperty(win_name, cv2.WND_PROP_VISIBLE) < 1:
            break

    cv2.destroyAllWindows()


def run_vcam(
    args: argparse.Namespace,
    cap: cv2.VideoCapture | SyntheticSource,
    is_file: bool,
    atlas: np.ndarray,
    idx_lut: np.ndarray,
) -> None:
    try:
        import pyvirtualcam
    except ImportError:
        sys.exit("Error: Falta 'pyvirtualcam'. Ejecuta: pip install pyvirtualcam")

    cell_h, cell_w = atlas.shape[1], atlas.shape[2]
    max_cols = args.width // cell_w
    max_rows = args.height // cell_h
    fg_bgr = TINTS_BGR[args.tint]

    try:
        vcam_ctx = pyvirtualcam.Camera(
            width=args.width,
            height=args.height,
            fps=args.fps,
            fmt=pyvirtualcam.PixelFormat.BGR,
        )
    except RuntimeError as exc:
        sys.exit(
            f"Error iniciando cámara virtual: {exc}\n"
            "En Windows necesitas tener instalado OBS Studio o Unity Capture (DirectShow)."
        )

    with vcam_ctx as vcam:
        print(f"[VCAM] Activa en '{vcam.device}' ({args.width}x{args.height} @ {args.fps} FPS). Ctrl+C para detener.")
        while True:
            ret, frame = read_frame(cap, is_file)
            if not ret or frame is None:
                break
            if args.mirror:
                frame = cv2.flip(frame, 1)

            fh, fw = frame.shape[:2]
            cols, rows = calc_dims(fw, fh, max_cols, max_rows, cell_w, cell_h)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

            out_img = render_ascii_bgr(
                gray,
                frame if args.color else None,
                atlas,
                idx_lut,
                cols,
                rows,
                args.width,
                args.height,
                fg_bgr,
                args.color,
            )
            vcam.send(out_img)

            if args.preview:
                cv2.imshow("VCAM Preview (ESC para salir)", out_img)
                if (cv2.waitKey(1) & 0xFF) == 27:
                    break

            vcam.sleep_until_next_frame()

    if args.preview:
        cv2.destroyAllWindows()


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="ASCII Camera local-first de alto rendimiento.")
    p.add_argument("--list-cams", action="store_true", help="Lista índices de cámaras disponibles.")
    p.add_argument("-s", "--source", type=str, default=None, help="'demo', ruta a video (.mp4) o índice de cámara.")
    p.add_argument("-m", "--mode", choices=["terminal", "window", "vcam"], default="terminal")
    p.add_argument("-c", "--cam", type=int, default=0, help="Índice de cámara si no se usa --source (default: 0).")
    p.add_argument("--fps", type=int, default=30, help="FPS objetivo, ej: 30 o 60 (default: 30).")
    p.add_argument("--width", type=int, default=1280, help="Ancho salida window/vcam (default: 1280).")
    p.add_argument("--height", type=int, default=720, help="Alto salida window/vcam (default: 720).")
    p.add_argument("--cell", type=int, default=8, help="Ancho de celda en px para window/vcam (default: 8).")
    p.add_argument("--tint", choices=list(TINTS_BGR.keys()), default="white", help="Color del texto ASCII.")
    p.add_argument("--color", action="store_true", help="Colores RGB reales de la fuente (window/vcam).")
    p.add_argument("--invert", action="store_true", help="Invierte la luminancia de los caracteres.")
    p.add_argument("--mirror", action="store_true", help="Modo espejo horizontal.")
    p.add_argument("--chars", type=str, default=DEFAULT_CHARS, help="Paleta ASCII ordenada de oscuro a claro.")
    p.add_argument("--backend", choices=["auto", "dshow", "msmf"], default="auto", help="Backend de captura.")
    p.add_argument("--preview", action="store_true", help="Muestra vista previa local en modo vcam.")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    if args.list_cams:
        list_cameras(backend_name=args.backend)
        return

    req_w, req_h = (640, 480) if args.mode == "terminal" else (args.width, args.height)
    cap, is_file = open_source(args.source, args.cam, args.fps, req_w, req_h, args.backend)
    ascii_lut, idx_lut = build_luts(args.chars, args.invert)

    try:
        if args.mode == "terminal":
            run_terminal(args, cap, is_file, ascii_lut)
        else:
            atlas = build_font_atlas(args.chars, args.invert, cell_w=args.cell, cell_h=args.cell * 2)
            if args.mode == "window":
                run_window(args, cap, is_file, atlas, idx_lut)
            else:
                run_vcam(args, cap, is_file, atlas, idx_lut)
    except KeyboardInterrupt:
        pass
    finally:
        cap.release()


if __name__ == "__main__":
    main()