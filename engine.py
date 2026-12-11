"""Moteur : masque du texte + reconstruction du fond + réencodage avec audio."""
import os
import subprocess
import threading
import urllib.request
from pathlib import Path

import cv2
import numpy as np

# Modèle LaMa au format ONNX (téléchargé une seule fois, ~200 Mo)
MODEL_URL = "https://huggingface.co/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx"
MODEL_DIR = Path(os.environ.get("APPDATA", Path.home())) / "VideoTextRemover"
MODEL_PATH = MODEL_DIR / "lama_fp32.onnx"


class Cancelled(Exception):
    pass


# ------------------------------------------------------------------ ffmpeg
def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


# ------------------------------------------------------------------ masques
def text_mask(roi):
    """Masque précis des lettres dans une zone : retourne (masque, 'ok'|'full')."""
    h, w = roi.shape[:2]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    k = int(np.clip(min(h, w) * 0.35, 7, 31)) | 1
    ker = cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
    s = cv2.max(cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, ker),
                cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, ker))
    t, _ = cv2.threshold(s, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    m = ((s > max(t, 28)) * 255).astype(np.uint8)
    d = max(2, int(h * 0.05))
    m = cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * d + 1, 2 * d + 1)))
    ratio = m.mean() / 255.0
    if ratio < 0.004:
        return np.zeros_like(m), "ok"      # pas de texte sur cette frame
    if ratio > 0.6:
        return np.full_like(m, 255), "full"  # fond trop texturé : on prend toute la zone
    return m, "ok"


def make_mask(frame, boxes, precise):
    H, W = frame.shape[:2]
    mask = np.zeros((H, W), np.uint8)
    for x, y, w, h in boxes:
        x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
        if x1 - x0 < 4 or y1 - y0 < 4:
            continue
        if precise:
            m, _ = text_mask(frame[y0:y1, x0:x1])
        else:
            m = np.full((y1 - y0, x1 - x0), 255, np.uint8)
        mask[y0:y1, x0:x1] = np.maximum(mask[y0:y1, x0:x1], m)
    return mask


# ------------------------------------------------------------------ inpainting
def fast_inpaint(frame, mask):
    ys, xs = np.where(mask > 0)
    if len(ys) == 0:
        return frame
    H, W = mask.shape
    p = 12
    y0, y1, x0, x1 = max(ys.min() - p, 0), min(ys.max() + p, H), max(xs.min() - p, 0), min(xs.max() + p, W)
    out = frame.copy()
    out[y0:y1, x0:x1] = cv2.inpaint(frame[y0:y1, x0:x1], mask[y0:y1, x0:x1], 5, cv2.INPAINT_TELEA)
    return out


def ensure_model(status):
    if MODEL_PATH.exists() and MODEL_PATH.stat().st_size > 10_000_000:
        return MODEL_PATH
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    tmp = MODEL_PATH.with_suffix(".part")

    def hook(b, bs, total):
        if total > 0:
            status(f"Téléchargement du modèle IA… {min(b * bs, total) * 100 // total} %")

    urllib.request.urlretrieve(MODEL_URL, tmp, hook)
    tmp.replace(MODEL_PATH)
    return MODEL_PATH


class LamaOnnx:
    def __init__(self, status):
        import onnxruntime as ort
        path = ensure_model(status)
        avail = ort.get_available_providers()
        gpu = [p for p in ("DmlExecutionProvider", "CUDAExecutionProvider") if p in avail]
        last = ""
        # on essaie d'abord le GPU, puis le processeur ; chaque essai est validé par un test à blanc
        for prov in ([gpu] if gpu else []) + [[]]:
            try:
                so = ort.SessionOptions()
                so.enable_mem_pattern = False                    # obligatoire pour DirectML
                so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
                sess = ort.InferenceSession(str(path), sess_options=so,
                                            providers=prov + ["CPUExecutionProvider"])
                ins = sess.get_inputs()
                shp = ins[0].shape
                S = shp[2] if isinstance(shp[2], int) else 512
                sess.run(None, {ins[0].name: np.zeros((1, 3, S, S), np.float32),
                                ins[1].name: np.zeros((1, 1, S, S), np.float32)})
                self.sess, self.n_img, self.n_mask, self.S = sess, ins[0].name, ins[1].name, S
                self.provider = "GPU" if prov else "processeur (lent)"
                return
            except Exception as e:  # inclut les UnicodeDecodeError des messages Windows en français
                last = repr(e)[:200]
        raise RuntimeError("Modèle IA inutilisable : " + last)

    def _run(self, crop, mcrop):
        S = self.S
        img = cv2.cvtColor(cv2.resize(crop, (S, S), interpolation=cv2.INTER_AREA if crop.shape[0] > S else cv2.INTER_CUBIC),
                           cv2.COLOR_BGR2RGB)
        m = (cv2.resize(mcrop, (S, S), interpolation=cv2.INTER_NEAREST) > 127).astype(np.float32)
        x = (img.astype(np.float32) / 255.0).transpose(2, 0, 1)[None]
        out = self.sess.run(None, {self.n_img: x, self.n_mask: m[None, None]})[0][0].transpose(1, 2, 0)
        if out.max() <= 1.5:
            out = out * 255.0
        out = cv2.cvtColor(np.clip(out, 0, 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
        return cv2.resize(out, (crop.shape[1], crop.shape[0]), interpolation=cv2.INTER_CUBIC)

    def __call__(self, frame, mask):
        out = frame.copy()
        ys, xs = np.where(mask > 0)
        if len(ys) == 0:
            return out
        H, W = mask.shape
        x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
        T = int(min(max((y1 - y0) * 3, 384), H, W))
        s = max(T * 3 // 4, 64)
        for cy in range(y0, y1, s):
            for cx in range(x0, x1, s):
                ex, ey = min(cx + s, x1), min(cy + s, y1)
                if not mask[cy:ey, cx:ex].any():
                    continue
                tx = int(np.clip((cx + ex) // 2 - T // 2, 0, W - T))
                ty = int(np.clip((cy + ey) // 2 - T // 2, 0, H - T))
                crop, mc = frame[ty:ty + T, tx:tx + T], mask[ty:ty + T, tx:tx + T]
                res = self._run(crop, mc)
                a = cv2.GaussianBlur(mc, (0, 0), 2).astype(np.float32) / 255.0
                cell = np.zeros_like(a)
                cell[cy - ty:ey - ty, cx - tx:ex - tx] = 1.0
                a = (np.maximum(a, (mc > 0)) * cell)[..., None]
                out[ty:ty + T, tx:tx + T] = (crop * (1 - a) + res * a).astype(np.uint8)
        return out


# ------------------------------------------------------------------ pipeline
def video_info(path):
    cap = cv2.VideoCapture(str(path))
    info = (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            cap.get(cv2.CAP_PROP_FPS) or 25.0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)))
    cap.release()
    return info


def process_video(src, dst, boxes, use_ai=False, precise=True, progress=lambda f, m: None,
                  cancel: threading.Event = None):
    W, H, fps, n = video_info(src)
    if not boxes:
        raise ValueError("Aucune zone sélectionnée.")
    inpaint = fast_inpaint
    if use_ai:
        try:
            inpaint = LamaOnnx(lambda m: progress(0.0, m))
            progress(0.0, "Moteur IA : " + inpaint.provider)
        except Exception as e:  # pas de réseau, modèle incompatible…
            progress(0.0, "Modèle IA indisponible, passage en mode rapide.")
            inpaint = fast_inpaint
            print("IA indisponible :", e)

    cap = cv2.VideoCapture(str(src))
    cmd = [ffmpeg_exe(), "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
           "-i", str(src), "-map", "0:v:0", "-map", "1:a?",
           "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
           "-c:v", "libx264", "-crf", "17", "-preset", "medium", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-shortest", str(dst)]
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    i = 0
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            ok, frame = cap.read()
            if not ok:
                break
            mask = make_mask(frame, boxes, precise)
            if mask.any():
                try:
                    res = inpaint(frame, mask)
                except Exception as e:  # l'IA plante en cours de route -> mode rapide
                    print("Erreur IA :", repr(e)[:200])
                    progress(i / max(n, 1), "L'IA a échoué, passage en mode rapide.")
                    inpaint = fast_inpaint
                    res = inpaint(frame, mask)
            else:
                res = frame
            ff.stdin.write(res.tobytes())
            i += 1
            if i % 5 == 0 or i == n:
                progress(min(i / max(n, 1), 1.0), f"Image {i}/{n}")
        ff.stdin.close()
        err = ff.stderr.read().decode(errors="ignore")
        if ff.wait() != 0:
            raise RuntimeError("Erreur d'encodage : " + err[-400:])
    except BaseException:
        try:
            ff.kill()
        except Exception:
            pass
        if cancel is not None and cancel.is_set():
            Path(dst).unlink(missing_ok=True)
        raise
    finally:
        cap.release()
    progress(1.0, "Terminé")
    return dst
