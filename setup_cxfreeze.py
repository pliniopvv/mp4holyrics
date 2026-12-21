import sys
from pathlib import Path

from cx_Freeze import Executable, setup

BASE_DIR = Path(__file__).parent

build_exe_options = {
    # Inclui pacotes usados pelo app e dependências dinâmicas comuns do MoviePy.
    "packages": [
        "tkinter",
        "PIL",
        "moviepy",
        "imageio",
        "imageio_ffmpeg",
        "numpy",
        "decorator",
        "proglog",
    ],
    "includes": [
        "tkinter.ttk",
    ],
    "excludes": [
        "pytest",
        "unittest",
        "email",
        "http.server",
    ],
    # Inclua arquivos extras aqui se necessário (ex.: ffmpeg.exe no Windows).
    # Exemplo: ("C:/ffmpeg/bin/ffmpeg.exe", "ffmpeg.exe")
    "include_files": [],
    "include_msvcr": True,
}

base = "Win32GUI" if sys.platform == "win32" else None

executables = [
    Executable(
        script=str(BASE_DIR / "src" / "main.py"),
        base=base,
        target_name="video-cropper.exe" if sys.platform == "win32" else "video-cropper",
    )
]

setup(
    name="video-cropper-4x1",
    version="0.1.0",
    description="Aplicativo desktop para recorte de vídeos em 2688x672 (4:1).",
    options={"build_exe": build_exe_options},
    executables=executables,
)
