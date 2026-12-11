"""Video Text Remover : interface. Lancer : python gui.py"""
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
import cv2
from PIL import Image, ImageTk

import engine

CW, CH = 760, 430  # taille de la zone d'aperçu
RED = "#ff3b30"


def open_path(p):
    if sys.platform.startswith("win"):
        os.startfile(p)  # noqa
    elif sys.platform == "darwin":
        subprocess.run(["open", p])
    else:
        subprocess.run(["xdg-open", p])


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("system")
        ctk.set_default_color_theme("blue")
        self.title("Video Text Remover")
        self.geometry("1120x640")
        self.minsize(1040, 600)

        self.src = self.out = None
        self.cap = None
        self.vw = self.vh = self.nframes = 0
        self.boxes = []            # (x, y, w, h) en pixels vidéo
        self.scale, self.offx, self.offy = 1.0, 0, 0
        self.drag_start = self.drag_rect = None
        self.q = queue.Queue()
        self.cancel = threading.Event()
        self.running = False
        self._photo = None
        self._build()
        self.after(100, self._poll)

    # ------------------------------------------------------------ UI
    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=0)
        self.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(self)
        left.grid(row=0, column=0, padx=(16, 8), pady=16, sticky="nsew")
        self.canvas = tk.Canvas(left, width=CW, height=CH, bg="#1c1c1e", highlightthickness=0, cursor="crosshair")
        self.canvas.pack(padx=12, pady=(12, 6))
        self.canvas.create_text(CW // 2, CH // 2, fill="#aaaaaa", font=("Segoe UI", 16),
                                text="① Clique sur « Choisir une vidéo »")
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)

        self.slider = ctk.CTkSlider(left, from_=0, to=1, command=lambda v: self._show_frame(int(v)), state="disabled")
        self.slider.pack(fill="x", padx=20, pady=(4, 2))
        self.hint = ctk.CTkLabel(left, text="Glisse le curseur pour trouver une image où le texte est visible.",
                                 text_color="gray")
        self.hint.pack(pady=(0, 10))

        right = ctk.CTkFrame(self, width=300)
        right.grid(row=0, column=1, padx=(8, 16), pady=16, sticky="ns")
        right.grid_propagate(False)
        H = lambda t: ctk.CTkLabel(right, text=t, font=ctk.CTkFont(size=15, weight="bold"), anchor="w")

        H("① Vidéo").pack(fill="x", padx=16, pady=(16, 4))
        ctk.CTkButton(right, text="Choisir une vidéo…", command=self.pick).pack(fill="x", padx=16)
        self.file_lbl = ctk.CTkLabel(right, text="Aucune vidéo", text_color="gray", wraplength=260, anchor="w", justify="left")
        self.file_lbl.pack(fill="x", padx=16, pady=(4, 0))

        H("② Entoure le texte").pack(fill="x", padx=16, pady=(16, 4))
        ctk.CTkLabel(right, text="Dessine un rectangle à la souris autour du texte.\nTu peux en ajouter plusieurs.",
                     anchor="w", justify="left", text_color="gray").pack(fill="x", padx=16)
        row = ctk.CTkFrame(right, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=6)
        ctk.CTkButton(row, text="Annuler la dernière", width=130, fg_color="gray40", command=self.undo).pack(side="left")
        ctk.CTkButton(row, text="Tout effacer", width=100, fg_color="gray40", command=self.clear).pack(side="right")
        self.zone_lbl = ctk.CTkLabel(right, text="0 zone", anchor="w")
        self.zone_lbl.pack(fill="x", padx=16)

        H("③ Qualité").pack(fill="x", padx=16, pady=(14, 4))
        self.quality = ctk.CTkSegmentedButton(right, values=["Rapide", "IA (meilleur)"])
        self.quality.set("Rapide")
        self.quality.pack(fill="x", padx=16)
        ctk.CTkLabel(right, text="IA : plus lent. Télécharge un modèle (~200 Mo)\nla première fois.",
                     anchor="w", justify="left", text_color="gray").pack(fill="x", padx=16)
        self.precise = ctk.CTkCheckBox(right, text="Effacer seulement les lettres")
        self.precise.select()
        self.precise.pack(anchor="w", padx=16, pady=(8, 0))
        ctk.CTkLabel(right, text="Décoche pour effacer toute la zone.", text_color="gray",
                     anchor="w").pack(fill="x", padx=36)

        self.go = ctk.CTkButton(right, text="Supprimer le texte", height=42,
                                font=ctk.CTkFont(size=15, weight="bold"), command=self.start)
        self.go.pack(fill="x", padx=16, pady=(18, 6))
        self.bar = ctk.CTkProgressBar(right)
        self.bar.set(0)
        self.bar.pack(fill="x", padx=16)
        self.status = ctk.CTkLabel(right, text="", text_color="gray", wraplength=260, anchor="w", justify="left")
        self.status.pack(fill="x", padx=16, pady=4)
        self.after_row = ctk.CTkFrame(right, fg_color="transparent")

    # ------------------------------------------------------------ vidéo
    def pick(self):
        p = filedialog.askopenfilename(title="Choisir une vidéo",
                                       filetypes=[("Vidéos", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v"), ("Tous", "*.*")])
        if not p:
            return
        cap = cv2.VideoCapture(p)
        if not cap.isOpened():
            messagebox.showerror("Erreur", "Impossible d'ouvrir cette vidéo.")
            return
        if self.cap:
            self.cap.release()
        self.cap, self.src = cap, p
        self.vw, self.vh, _, self.nframes = engine.video_info(p)
        self.scale = min(CW / self.vw, CH / self.vh)
        self.out = str(Path(p).with_name(Path(p).stem + "_sans_texte.mp4"))
        self.file_lbl.configure(text=f"{Path(p).name}\n{self.vw}×{self.vh}", text_color=("black", "white"))
        self.boxes.clear()
        self.slider.configure(state="normal", to=max(self.nframes - 1, 1))
        self.slider.set(0)
        self.after_row.pack_forget()
        self.bar.set(0)
        self.status.configure(text="")
        self._show_frame(0)
        self._update_zone_lbl()

    def _show_frame(self, idx):
        if not self.cap:
            return
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, fr = self.cap.read()
        if not ok:
            return
        dw, dh = int(self.vw * self.scale), int(self.vh * self.scale)
        img = Image.fromarray(cv2.cvtColor(cv2.resize(fr, (dw, dh), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB))
        self._photo = ImageTk.PhotoImage(img)
        self.offx, self.offy = (CW - dw) // 2, (CH - dh) // 2
        self.canvas.delete("all")
        self.canvas.create_image(self.offx, self.offy, anchor="nw", image=self._photo)
        self._draw_boxes()

    # ------------------------------------------------------------ zones
    def _clamp(self, x, y):
        return (min(max(x, self.offx), self.offx + self.vw * self.scale),
                min(max(y, self.offy), self.offy + self.vh * self.scale))

    def _press(self, e):
        if not self.cap or self.running:
            return
        self.drag_start = self._clamp(e.x, e.y)
        self.drag_rect = self.canvas.create_rectangle(*self.drag_start, *self.drag_start, outline=RED, width=2, dash=(4, 3))

    def _motion(self, e):
        if self.drag_rect:
            x, y = self._clamp(e.x, e.y)
            self.canvas.coords(self.drag_rect, *self.drag_start, x, y)

    def _release(self, e):
        if not self.drag_rect:
            return
        x, y = self._clamp(e.x, e.y)
        x0, x1 = sorted((self.drag_start[0], x))
        y0, y1 = sorted((self.drag_start[1], y))
        self.canvas.delete(self.drag_rect)
        self.drag_rect = None
        if x1 - x0 > 8 and y1 - y0 > 8:
            vx, vy = int((x0 - self.offx) / self.scale), int((y0 - self.offy) / self.scale)
            vw, vh = int((x1 - x0) / self.scale), int((y1 - y0) / self.scale)
            self.boxes.append((vx, vy, vw, vh))
        self._draw_boxes()
        self._update_zone_lbl()

    def _draw_boxes(self):
        self.canvas.delete("box")
        for i, (x, y, w, h) in enumerate(self.boxes, 1):
            a, b = self.offx + x * self.scale, self.offy + y * self.scale
            self.canvas.create_rectangle(a, b, a + w * self.scale, b + h * self.scale, outline=RED, width=2, tags="box")
            self.canvas.create_text(a + 6, b + 4, text=str(i), anchor="nw", fill=RED, font=("Segoe UI", 11, "bold"), tags="box")

    def undo(self):
        if self.boxes and not self.running:
            self.boxes.pop()
            self._draw_boxes()
            self._update_zone_lbl()

    def clear(self):
        if not self.running:
            self.boxes.clear()
            self._draw_boxes()
            self._update_zone_lbl()

    def _update_zone_lbl(self):
        n = len(self.boxes)
        self.zone_lbl.configure(text=f"{n} zone{'s' if n > 1 else ''} sélectionnée{'s' if n > 1 else ''}")

    # ------------------------------------------------------------ traitement
    def start(self):
        if self.running:
            self.cancel.set()
            self.go.configure(text="Annulation…", state="disabled")
            return
        if not self.src:
            messagebox.showinfo("Video Text Remover", "Choisis d'abord une vidéo.")
            return
        if not self.boxes:
            messagebox.showinfo("Video Text Remover", "Dessine un rectangle autour du texte à supprimer.")
            return
        p = filedialog.asksaveasfilename(title="Enregistrer la vidéo", defaultextension=".mp4",
                                         initialfile=Path(self.out).name, initialdir=str(Path(self.out).parent),
                                         filetypes=[("MP4", "*.mp4")])
        if not p:
            return
        self.out = p
        self.cancel.clear()
        self.running = True
        self.after_row.pack_forget()
        self.go.configure(text="Annuler", fg_color="#c0392b", hover_color="#a93226")
        use_ai = self.quality.get().startswith("IA")
        precise = bool(self.precise.get())
        boxes = list(self.boxes)

        def work():
            try:
                engine.process_video(self.src, self.out, boxes, use_ai, precise,
                                     lambda f, m: self.q.put(("p", f, m)), self.cancel)
                self.q.put(("done",))
            except engine.Cancelled:
                self.q.put(("cancel",))
            except Exception as e:
                self.q.put(("err", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                m = self.q.get_nowait()
                if m[0] == "p":
                    self.bar.set(m[1])
                    self.status.configure(text=m[2])
                else:
                    self._finish(m)
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _finish(self, m):
        self.running = False
        self.go.configure(text="Supprimer le texte", state="normal", fg_color=ctk.ThemeManager.theme["CTkButton"]["fg_color"],
                          hover_color=ctk.ThemeManager.theme["CTkButton"]["hover_color"])
        if m[0] == "done":
            self.bar.set(1)
            self.status.configure(text="✅ Terminé !")
            for w in self.after_row.winfo_children():
                w.destroy()
            ctk.CTkButton(self.after_row, text="Ouvrir la vidéo", command=lambda: open_path(self.out)).pack(fill="x", pady=2)
            ctk.CTkButton(self.after_row, text="Ouvrir le dossier", fg_color="gray40",
                          command=lambda: open_path(str(Path(self.out).parent))).pack(fill="x", pady=2)
            self.after_row.pack(fill="x", padx=16, pady=4)
        elif m[0] == "cancel":
            self.bar.set(0)
            self.status.configure(text="Annulé.")
        else:
            self.bar.set(0)
            self.status.configure(text="Erreur : " + m[1])
            messagebox.showerror("Erreur", m[1])


if __name__ == "__main__":
    App().mainloop()
