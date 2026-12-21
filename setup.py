from pathlib import Path
from setuptools import find_packages, setup

BASE_DIR = Path(__file__).parent
readme_path = BASE_DIR / "README.md"
long_description = readme_path.read_text(encoding="utf-8") if readme_path.exists() else ""

setup(
    name="video-cropper-4x1",
    version="0.1.0",
    description="Aplicativo desktop em Python com MoviePy e Tkinter para recorte e redimensionamento em 2688x672 (4:1).",
    long_description=long_description,
    long_description_content_type="text/markdown",
    python_requires=">=3.9",
    packages=find_packages(),
    py_modules=["crop_video"],  # Use se crop_video.py estiver na raiz em vez de dentro de um pacote
    install_requires=[
        "moviepy>=1.0.3,<3.0",
        "pillow>=10.0.0",
        "numpy>=1.24.0",
    ],
    entry_points={
        "console_scripts": [
            "video-cropper=crop_video:main",
        ],
    },
    classifiers=[
        "Programming Language :: Python :: 3",
        "Operating System :: OS Independent",
        "Topic :: Multimedia :: Video",
    ],
)

