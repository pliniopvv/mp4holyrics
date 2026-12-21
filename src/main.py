from dataclasses import dataclass
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import messagebox
from PIL import Image, ImageTk

try:
    from moviepy import VideoFileClip  # MoviePy 2.x
except ImportError:
    from moviepy.editor import VideoFileClip  # MoviePy 1.x

TARGET_WIDTH = 2688
TARGET_HEIGHT = 672
ASPECT_RATIO = TARGET_WIDTH / TARGET_HEIGHT  # 4:1

INPUT_DIR = Path("./videos")
OUTPUT_DIR = Path("./videos/output")
VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv", ".webm", ".m4v"}


@dataclass
class RenderJob:
    src_path: Path
    out_path: Path
    coords: tuple[int, int, int, int]
    ref_size: tuple[int, int]


def _crop_clip(clip, x1: int, y1: int, x2: int, y2: int):
    if hasattr(clip, "cropped"):
        return clip.cropped(x1=x1, y1=y1, x2=x2, y2=y2)
    return clip.crop(x1=x1, y1=y1, x2=x2, y2=y2)


def _resize_clip(clip, width: int, height: int):
    if hasattr(clip, "resized"):
        return clip.resized((width, height))
    return clip.resize((width, height))


class InteractiveQueueCropApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"Corte por vídeo -> {TARGET_WIDTH}x{TARGET_HEIGHT}")

        self.videos = self._find_videos()
        self.current_idx = 0

        self.preview_clip = None
        self.orig_w = 0
        self.orig_h = 0
        self.scale_factor = 1.0

        self.start_x = None
        self.start_y = None
        self.rect = None
        self.crop_coords = None

        # Fila e thread de exportação em segundo plano
        self.job_queue: queue.Queue[RenderJob | None] = queue.Queue()
        self.pending_jobs = 0
        self.errors: list[str] = []
        self.closing = False

        self.worker = threading.Thread(target=self._worker_loop, daemon=True)
        self.worker.start()

        self.canvas = tk.Canvas(root, cursor="cross", bg="#222222")
        self.canvas.pack()

        self.lbl_selection = tk.Label(root, text="")
        self.lbl_selection.pack(pady=2)

        self.lbl_worker = tk.Label(root, text="Fila de salvamento: ociosa", fg="#2b6cb0")
        self.lbl_worker.pack(pady=2)

        bottom = tk.Frame(root)
        bottom.pack(fill=tk.X, padx=8, pady=6)

        self.btn_skip = tk.Button(
            bottom,
            text="Pular",
            command=self.skip_current,
            state=tk.DISABLED if not self.videos else tk.NORMAL,
        )
        self.btn_skip.pack(side=tk.RIGHT, padx=(4, 0))

        self.btn_enqueue = tk.Button(
            bottom,
            text="Enfileirar corte e próximo",
            command=self.enqueue_current_and_next,
            state=tk.DISABLED,
        )
        self.btn_enqueue.pack(side=tk.RIGHT, padx=4)

        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._load_video_at(0)

    def _find_videos(self) -> list[Path]:
        if not INPUT_DIR.exists():
            return []
        return [
            p
            for p in sorted(INPUT_DIR.iterdir())
            if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
        ]

    def _close_preview(self):
        if self.preview_clip is not None:
            try:
                self.preview_clip.close()
            except Exception:
                pass
            self.preview_clip = None

    def on_close(self):
        self.closing = True
        self._close_preview()
        self.job_queue.put(None)
        self.root.destroy()

    def _load_video_at(self, idx: int):
        self._close_preview()
        self.rect = None
        self.crop_coords = None
        self.btn_enqueue.config(state=tk.DISABLED)

        if idx >= len(self.videos):
            self.btn_skip.config(state=tk.DISABLED)
            self.canvas.delete("all")
            self.lbl_selection.config(
                text="Todos os vídeos foram selecionados. Aguarde a fila terminar de salvar."
            )
            return

        self.current_idx = idx
        video_path = self.videos[idx]

        try:
            self.preview_clip = VideoFileClip(str(video_path))
            t = (
                min(1.0, self.preview_clip.duration / 2)
                if self.preview_clip.duration
                else 0.0
            )
            frame = self.preview_clip.get_frame(t)
        except Exception as e:
            self.lbl_selection.config(text=f"Erro ao abrir {video_path.name}: {e}")
            return

        self.orig_h, self.orig_w, _ = frame.shape
        image = Image.fromarray(frame)

        self.scale_factor = min(1000 / self.orig_w, 600 / self.orig_h, 1.0)
        disp_w = max(1, int(self.orig_w * self.scale_factor))
        disp_h = max(1, int(self.orig_h * self.scale_factor))

        self.display_image = image.resize((disp_w, disp_h), Image.Resampling.LANCZOS)
        self.tk_image = ImageTk.PhotoImage(self.display_image)

        self.canvas.config(width=disp_w, height=disp_h)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor=tk.NW, image=self.tk_image)

        self.lbl_selection.config(
            text=(
                f"[{idx + 1}/{len(self.videos)}] {video_path.name} "
                f"({self.orig_w}x{self.orig_h}) — arraste 4:1 e clique em Enfileirar"
            )
        )

    def on_press(self, event):
        if not self.preview_clip:
            return
        self.start_x, self.start_y = event.x, event.y
        if self.rect:
            self.canvas.delete(self.rect)
        self.rect = self.canvas.create_rectangle(
            self.start_x,
            self.start_y,
            self.start_x + 1,
            self.start_y + 1,
            outline="red",
            width=2,
        )

    def on_drag(self, event):
        if not self.preview_clip or self.start_x is None:
            return

        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()

        cur_x = max(0, min(event.x, cw))
        width = cur_x - self.start_x
        sign_y = 1 if event.y >= self.start_y else -1
        height = abs(width) / ASPECT_RATIO * sign_y
        cur_y = self.start_y + height

        if cur_y < 0 or cur_y > ch:
            cur_y = max(0, min(cur_y, ch))
            height = cur_y - self.start_y
            sign_x = 1 if width >= 0 else -1
            width = abs(height) * ASPECT_RATIO * sign_x
            cur_x = self.start_x + width

        self.canvas.coords(self.rect, self.start_x, self.start_y, cur_x, cur_y)

    def on_release(self, event):
        if not self.preview_clip or not self.rect:
            return

        x1, y1, x2, y2 = self.canvas.coords(self.rect)
        rx1, ry1 = min(x1, x2), min(y1, y2)
        rx2, ry2 = max(x1, x2), max(y1, y2)
        if (rx2 - rx1) < 10 or (ry2 - ry1) < 10:
            return

        ox1 = max(0, min(int(rx1 / self.scale_factor), self.orig_w))
        oy1 = max(0, min(int(ry1 / self.scale_factor), self.orig_h))
        ox2 = max(0, min(int(rx2 / self.scale_factor), self.orig_w))
        oy2 = max(0, min(int(ry2 / self.scale_factor), self.orig_h))
        if ox2 <= ox1 or oy2 <= oy1:
            return

        self.crop_coords = (ox1, oy1, ox2, oy2)
        self.btn_enqueue.config(state=tk.NORMAL)
        self.lbl_selection.config(
            text=(
                f"[{self.current_idx + 1}/{len(self.videos)}] "
                f"{self.videos[self.current_idx].name} — "
                f"Corte: ({ox1}, {oy1}) -> ({ox2}, {oy2})"
            )
        )

    def enqueue_current_and_next(self):
        if not self.crop_coords or self.current_idx >= len(self.videos):
            return

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        src_path = self.videos[self.current_idx]
        out_path = OUTPUT_DIR / f"{src_path.stem}_{TARGET_WIDTH}x{TARGET_HEIGHT}.mp4"

        job = RenderJob(
            src_path=src_path,
            out_path=out_path,
            coords=self.crop_coords,
            ref_size=(self.orig_w, self.orig_h),
        )
        self.pending_jobs += 1
        self.job_queue.put(job)
        self._update_worker_label(f"Na fila: {self.pending_jobs} vídeo(s)")

        self._load_video_at(self.current_idx + 1)

    def skip_current(self):
        self._load_video_at(self.current_idx + 1)

    def _update_worker_label(self, text: str):
        if not self.closing:
            self.lbl_worker.config(text=f"Fila de salvamento: {text}")

    def _worker_loop(self):
        while True:
            job = self.job_queue.get()
            if job is None:
                self.job_queue.task_done()
                break

            self.root.after(0, self._update_worker_label, f"salvando {job.src_path.name}...")

            clip = cropped = resized = None
            try:
                clip = VideoFileClip(str(job.src_path))
                ref_w, ref_h = job.ref_size
                x1, y1, x2, y2 = job.coords

                # Escala proporcional caso o vídeo tenha resolução diferente do preview
                sx = clip.w / ref_w if ref_w else 1.0
                sy = clip.h / ref_h if ref_h else 1.0
                cx1 = max(0, min(int(x1 * sx), clip.w))
                cy1 = max(0, min(int(y1 * sy), clip.h))
                cx2 = max(cx1 + 1, min(int(x2 * sx), clip.w))
                cy2 = max(cy1 + 1, min(int(y2 * sy), clip.h))

                cropped = _crop_clip(clip, cx1, cy1, cx2, cy2)
                resized = _resize_clip(cropped, TARGET_WIDTH, TARGET_HEIGHT)
                resized.write_videofile(
                    str(job.out_path), codec="libx264", audio_codec="aac"
                )
            except Exception as e:
                self.errors.append(f"{job.src_path.name}: {e}")
            finally:
                for obj in (resized, cropped, clip):
                    if obj is not None:
                        try:
                            obj.close()
                        except Exception:
                            pass
                self.pending_jobs = max(0, self.pending_jobs - 1)
                self.job_queue.task_done()

            if self.pending_jobs == 0:
                self.root.after(0, self._on_queue_drained)
            else:
                self.root.after(
                    0, self._update_worker_label, f"restam {self.pending_jobs} vídeo(s)"
                )

    def _on_queue_drained(self):
        if self.closing:
            return
        self._update_worker_label("concluído")
        if self.errors:
            msg = "\n".join(self.errors)
            self.errors.clear()
            messagebox.showwarning("Salvamento com erros", msg)


def main():
    root = tk.Tk()
    InteractiveQueueCropApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
