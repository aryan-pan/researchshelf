"""Write the app icons (Windows .ico, macOS .icns) from the web app's icon."""

from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "web" / "public" / "icon-512.png"


def main() -> None:
    out = HERE / "build"
    out.mkdir(exist_ok=True)
    image = Image.open(SOURCE).convert("RGBA")
    image.save(out / "researchshelf.ico",
               sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    image.save(out / "researchshelf.icns")
    image.save(out / "researchshelf.png")


if __name__ == "__main__":
    main()
