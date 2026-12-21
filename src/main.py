from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import json
import queue
import shutil
import threading
import tkinter as tk
from tkinter import messagebox

from PIL import Image, ImageTk

# Compatibilidade Pillow>=10 com MoviePy 1.x (ANTIALIAS removido no Pillow 10)
if not hasattr(Image, "ANTIALIAS"):
    Image.ANTIALIAS = Image.Resampling.LANCZOS

try:
    from moviepy import VideoFileClip  # MoviePy 2.x
except ImportError:
    from moviepy.editor import VideoFileClip  # MoviePy 1.x

TARGET_WIDTH = 2688
TARGET_HEIGHT = 672
ASPECT_RATIO = TARGET_WIDTH / TARGET_HEIGHT  # 4:1

INPUT_DIR = Path("./videos")
OUTPUT_DIR = Path("./videos/output")
LOG_PATH = OUTPUT_DIR / "process_log.json"
VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv", ".webm", ".m4v"}


@dataclass
class RenderJob:
    src_path: Path
    out_path: Path
    coords: tuple[int, int, int, int]
    ref_size: tuple[int, int]
    log_name: str | None = None


def _crop_clip(clip, x1: int, y1: int, x2: int, y2: int):
    if hasattr(clip, "cropped"):
        return clip.cropped(x1=x1, y1=y1, x2=x2, y2=y2)
    return clip.crop(x1=x1, y1=y1, x2=x2, y2=y2)


def _resize_clip(clip, width: int, height: int):
    if hasattr(clip, "resized"):
        return clip.resized((width, height))
    return clip.resize((width, height))


def load_log() -> dict:
    if LOG_PATH.exists():
        try:
            data = json.loads(LOG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("processed"), dict):
                return data
        except Exception:
            pass
    return {"processed": {}}


def save_log(data: dict):
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class InteractiveQueueCropApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"Corte por vídeo -> {TARGET_WIDTH}x{TARGET_HEIGHT}")

        self.log_data = load_log()
        self.videos = self._find_videos()
        self.current_idx = 0

        self.mode = "pending"  # "pending" | "log"
        self.log_entries: list[dict] = []
        self.log_index = 0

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

        self._build_menu()

        self.canvas = tk.Canvas(root, cursor="cross", bg="#222222")
        self.canvas.pack()

        self.lbl_selection = tk.Label(root, text="")
        self.lbl_selection.pack(pady=2)

        self.lbl_worker = tk.Label(root, text="Fila de salvamento: ociosa", fg="#2b6cb0")
        self.lbl_worker.pack(pady=2)

        bottom = tk.Frame(root)
        bottom.pack(fill=tk.X, padx=8, pady=6)

        # Navegação do log (esquerda)
        nav = tk.Frame(bottom)
        nav.pack(side=tk.LEFT)
        self.btn_log_prev = tk.Button(nav, text="◀ Voltar", command=self.show_prev_log, width=10)
        self.btn_log_prev.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_log_next = tk.Button(nav, text="Próximo ▶", command=self.show_next_log, width=10)
        self.btn_log_next.pack(side=tk.LEFT)

        # Ações de edição (direita)
        actions = tk.Frame(bottom)
        actions.pack(side=tk.RIGHT)

        self.btn_skip = tk.Button(actions, text="Pular", command=self.skip_current)
        self.btn_skip.pack(side=tk.RIGHT, padx=(4, 0))

        self.btn_action = tk.Button(
            actions,
            text="Enfileirar corte e próximo",
            command=self.primary_action,
            state=tk.DISABLED,
        )
        self.btn_action.pack(side=tk.RIGHT, padx=4)

        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._load_video_at(0)

    def _build_menu(self):
        menubar = tk.Menu(self.root)

        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label="Recarregar lista de pendentes", command=self.reload_pending)
        file_menu.add_separator()
        file_menu.add_command(label="Sair", command=self.on_close)
        menubar.add_cascade(label="Arquivo", menu=file_menu)

        log_menu = tk.Menu(menubar, tearoff=0)
        log_menu.add_command(label="Ver log (navegar)", command=self.show_log_mode)
        log_menu.add_command(label="Reprocessar vídeo do log atual", command=self.reprocess_current_log)
        log_menu.add_command(label="Remover vídeo atual do log (marcar pendente)", command=self.remove_current_log_entry)
        menubar.add_cascade(label="Log", menu=log_menu)

        self.root.config(menu=menubar)

    def _find_videos(self) -> list[Path]:
        if not INPUT_DIR.exists():
            return []
        processed = self.log_data.get("processed", {})
        return [
            p
            for p in sorted(INPUT_DIR.iterdir())
            if p.is_file()
            and p.suffix.lower() in VIDEO_EXTENSIONS
            and p.name not in processed
        ]

    def _get_log_entries(self) -> list[dict]:
        processed = self.log_data.get("processed", {})
        items = list(processed.values())
        items.sort(key=lambda e: (e.get("processed_at", ""), e.get("filename", "")))
        return items

    def reload_pending(self):
        self.log_data = load_log()
        self.videos = self._find_videos()
        self.mode = "pending"
        self._load_video_at(0)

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

    # -------------------------
    # Modo pendentes (edição)
    # -------------------------
    def _load_video_at(self, idx: int):
        self.mode = "pending"
        self._close_preview()
        self.rect = None
        self.crop_coords = None
        self.btn_action.config(text="Enfileirar corte e próximo", state=tk.DISABLED, command=self.primary_action)
        self.btn_skip.config(state=tk.DISABLED if not self.videos else tk.NORMAL)

        if idx >= len(self.videos):
            self.canvas.delete("all")
            pending_msg = "Todos os vídeos pendentes foram selecionados."
            if self.pending_jobs > 0:
                pending_msg += " Aguarde a fila terminar de salvar."
            else:
                pending_msg += " Não há vídeos pendentes de edição."
            self.lbl_selection.config(text=pending_msg)
            return

        self.btn_skip.config(state=tk.NORMAL)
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
                f"[Pendente {idx + 1}/{len(self.videos)}] {video_path.name} "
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
        self.btn_action.config(state=tk.NORMAL)

        if self.mode == "log":
            name = self._current_log_name() or ""
            self.lbl_selection.config(
                text=(
                    f"[Log {self.log_index + 1}/{len(self.log_entries)}] {name} "
                    f"({self.orig_w}x{self.orig_h}) — Corte ajustado: ({ox1}, {oy1}) -> ({ox2}, {oy2})"
                )
            )
        else:
            self.lbl_selection.config(
                text=(
                    f"[Pendente {self.current_idx + 1}/{len(self.videos)}] "
                    f"{self.videos[self.current_idx].name} — "
                    f"Corte: ({ox1}, {oy1}) -> ({ox2}, {oy2})"
                )
            )

    def primary_action(self):
        if self.mode == "log":
            self.reprocess_current_log()
        else:
            self.enqueue_current_and_next()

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
            log_name=src_path.name,
        )
        self.pending_jobs += 1
        self.job_queue.put(job)
        self._update_worker_label(f"Na fila: {self.pending_jobs} vídeo(s)")

        self._load_video_at(self.current_idx + 1)

    def skip_current(self):
        if self.mode != "pending":
            return
        self._load_video_at(self.current_idx + 1)

    def _update_worker_label(self, text: str):
        if not self.closing:
            self.lbl_worker.config(text=f"Fila de salvamento: {text}")

    def _record_processed(self, job: RenderJob):
        if job.log_name is None:
            return
        self.log_data.setdefault("processed", {})[job.log_name] = {
            "filename": job.log_name,
            "crop": list(job.coords),
            "ref_size": list(job.ref_size),
            "output": job.out_path.name,
            "processed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        save_log(self.log_data)
        # Se estiver navegando no log, atualiza a lista (mantém posição quando possível)
        if self.mode == "log":
            current_name = self._current_log_name()
            self.log_entries = self._get_log_entries()
            if current_name:
                names = [e.get("filename") for e in self.log_entries]
                if current_name in names:
                    self.log_index = names.index(current_name)

    def _worker_loop(self):
        while True:
            job = self.job_queue.get()
            if job is None:
                self.job_queue.task_done()
                break

            self.root.after(0, self._update_worker_label, f"salvando {job.src_path.name}...")

            clip = cropped = resized = None
            success = False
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
                success = True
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

            if success:
                self.root.after(0, self._record_processed, job)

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

    # -------------------------
    # Modo log (navegação)
    # -------------------------
    def show_log_mode(self):
        self.log_entries = self._get_log_entries()
        if not self.log_entries:
            messagebox.showinfo("Log", "Nenhum vídeo processado no log.")
            return
        self.log_index = min(self.log_index, len(self.log_entries) - 1)
        self._load_log_at(self.log_index)

    def show_prev_log(self):
        self.log_entries = self._get_log_entries()
        if not self.log_entries:
            messagebox.showinfo("Log", "Nenhum vídeo processado no log.")
            return
        if self.mode != "log":
            self.log_index = len(self.log_entries) - 1
        else:
            self.log_index = (self.log_index - 1) % len(self.log_entries)
        self._load_log_at(self.log_index)

    def show_next_log(self):
        self.log_entries = self._get_log_entries()
        if not self.log_entries:
            messagebox.showinfo("Log", "Nenhum vídeo processado no log.")
            return
        if self.mode != "log":
            self.log_index = 0
        else:
            self.log_index = (self.log_index + 1) % len(self.log_entries)
        self._load_log_at(self.log_index)

    def _current_log_name(self):
        if self.mode == "log" and 0 <= self.log_index < len(self.log_entries):
            return self.log_entries[self.log_index].get("filename")
        return None

    def _load_log_at(self, idx: int):
        self.mode = "log"
        self._close_preview()
        self.rect = None
        self.crop_coords = None
        self.btn_skip.config(state=tk.DISABLED)
        self.btn_action.config(text="Reprocessar este vídeo", state=tk.NORMAL, command=self.primary_action)

        self.log_entries = self._get_log_entries()
        if not self.log_entries:
            self.canvas.delete("all")
            self.lbl_selection.config(text="Nenhum vídeo processado no log.")
            self.btn_action.config(state=tk.DISABLED)
            return

        self.log_index = max(0, min(idx, len(self.log_entries) - 1))
        entry = self.log_entries[self.log_index]
        name = entry.get("filename", "")
        src_path = INPUT_DIR / name

        if not src_path.exists():
            self.canvas.delete("all")
            self.lbl_selection.config(
                text=f"[Log {self.log_index + 1}/{len(self.log_entries)}] {name} — arquivo não encontrado em {INPUT_DIR}"
            )
            # ainda permite navegar/reprocessar (reprocess vai falhar com aviso)
            self.btn_action.config(state=tk.NORMAL)
            return

        try:
            self.preview_clip = VideoFileClip(str(src_path))
            t = (
                min(1.0, self.preview_clip.duration / 2)
                if self.preview_clip.duration
                else 0.0
            )
            frame = self.preview_clip.get_frame(t)
        except Exception as e:
            self.canvas.delete("all")
            self.lbl_selection.config(
                text=f"[Log {self.log_index + 1}/{len(self.log_entries)}] Erro ao abrir {name}: {e}"
            )
            self.btn_action.config(state=tk.NORMAL)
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

        # Desenha o retângulo do corte salvo (e permite reposicionar arrastando)
        crop = entry.get("crop") or []
        ref = entry.get("ref_size") or []
        crop_txt = ""
        if len(crop) == 4 and len(ref) == 2:
            ox1, oy1, ox2, oy2 = [int(v) for v in crop]
            ref_w, ref_h = [int(v) for v in ref]
            sx = self.orig_w / ref_w if ref_w else 1.0
            sy = self.orig_h / ref_h if ref_h else 1.0

            # Converte o corte salvo para coordenadas do frame atual (permite reposicionar)
            cx1 = max(0, min(int(ox1 * sx), self.orig_w))
            cy1 = max(0, min(int(oy1 * sy), self.orig_h))
            cx2 = max(0, min(int(ox2 * sx), self.orig_w))
            cy2 = max(0, min(int(oy2 * sy), self.orig_h))
            self.crop_coords = (cx1, cy1, cx2, cy2)

            dx1 = cx1 * self.scale_factor
            dy1 = cy1 * self.scale_factor
            dx2 = cx2 * self.scale_factor
            dy2 = cy2 * self.scale_factor
            self.rect = self.canvas.create_rectangle(
                dx1, dy1, dx2, dy2, outline="red", width=2
            )
            crop_txt = f"Corte: ({cx1}, {cy1}) -> ({cx2}, {cy2})"
            self.btn_action.config(state=tk.NORMAL)
        else:
            crop_txt = "Corte: (registro inválido) — arraste para definir um novo"
            self.btn_action.config(state=tk.DISABLED)

        processed_at = entry.get("processed_at", "")
        self.lbl_selection.config(
            text=(
                f"[Log {self.log_index + 1}/{len(self.log_entries)}] {name} "
                f"({self.orig_w}x{self.orig_h}) — {crop_txt} — Processado em: {processed_at} "
                f"(arraste para reposicionar)"
            )
        )

    def reprocess_current_log(self):
        if self.mode != "log":
            # Se estiver no modo pendente, abre o log no item atual/primeiro
            self.log_entries = self._get_log_entries()
            if not self.log_entries:
                messagebox.showinfo("Log", "Nenhum vídeo processado no log.")
                return
            self._load_log_at(min(self.log_index, len(self.log_entries) - 1))

        if not (0 <= self.log_index < len(self.log_entries)):
            messagebox.showinfo("Log", "Nenhum vídeo selecionado no log.")
            return

        entry = self.log_entries[self.log_index]
        name = entry.get("filename", "")
        src = INPUT_DIR / name
        if not src.exists():
            messagebox.showerror("Erro", f"Arquivo de origem não encontrado: {src}")
            return

        if not self.crop_coords:
            messagebox.showwarning("Log", "Defina/ajuste o retângulo de corte antes de reprocessar.")
            return

        output_name = entry.get("output") or f"{Path(name).stem}_{TARGET_WIDTH}x{TARGET_HEIGHT}.mp4"

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        job = RenderJob(
            src_path=src,
            out_path=OUTPUT_DIR / output_name,
            coords=tuple(int(v) for v in self.crop_coords),
            ref_size=(self.orig_w, self.orig_h),
            log_name=name,
        )
        self.pending_jobs += 1
        self.job_queue.put(job)
        self._update_worker_label(f"Na fila: {self.pending_jobs} vídeo(s) (reprocessando {name})")

    def remove_current_log_entry(self):
        if self.mode != "log" or not (0 <= self.log_index < len(self.log_entries)):
            messagebox.showinfo("Log", "Abra o log e selecione um vídeo para remover.")
            return
        entry = self.log_entries[self.log_index]
        name = entry.get("filename", "")
        if not messagebox.askyesno(
            "Remover do log",
            f"Remover '{name}' do log?\n\nEle voltará a aparecer como pendente ao recarregar a lista.",
        ):
            return
        self.log_data.get("processed", {}).pop(name, None)
        save_log(self.log_data)
        self.log_entries = self._get_log_entries()
        if not self.log_entries:
            self.mode = "pending"
            self.reload_pending()
            return
        self.log_index = min(self.log_index, len(self.log_entries) - 1)
        self._load_log_at(self.log_index)


def check_ffmpeg() -> tuple[bool, str]:
    """Verifica se o FFmpeg está disponível no PATH."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        return True, ffmpeg
    return False, ""


def main():
    root = tk.Tk()
    root.withdraw()
    ok, ffmpeg_path = check_ffmpeg()
    if not ok:
        messagebox.showerror(
            "FFmpeg não encontrado",
            "O FFmpeg não foi encontrado no sistema (PATH).\n\n"
            "Instale o FFmpeg e tente novamente.\n"
            "Windows: https://ffmpeg.org/download.html\n"
            "Linux: sudo apt install ffmpeg",
        )
        root.destroy()
        return

    root.deiconify()
    InteractiveQueueCropApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
