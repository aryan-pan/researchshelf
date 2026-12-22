#!/bin/sh
# Wrap dist/ResearchShelf (the PyInstaller folder) as an AppImage and a
# tarball. Usage: packaging/linux-appimage.sh <version> <appimagetool> <runtime>
# The runtime is given so that appimagetool doesn't download one itself.
set -eu
version="$1"
tool="$2"
runtime="$3"
here="$(cd "$(dirname "$0")" && pwd)"
root="$(dirname "$here")"
appdir="$root/dist/ResearchShelf.AppDir"

rm -rf "$appdir"
mkdir -p "$appdir/usr/lib"
cp -a "$root/dist/ResearchShelf" "$appdir/usr/lib/researchshelf"
cp "$here/build/researchshelf.png" "$appdir/researchshelf.png"
cat > "$appdir/researchshelf.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=ResearchShelf
Comment=Read, review and write with your research papers
Exec=ResearchShelf
Icon=researchshelf
Categories=Office;Education;Science;
Terminal=false
Actions=Quit;

[Desktop Action Quit]
Name=Quit ResearchShelf
Exec=ResearchShelf --quit
DESKTOP
cat > "$appdir/AppRun" <<'APPRUN'
#!/bin/sh
here="$(dirname "$(readlink -f "$0")")"
exec "$here/usr/lib/researchshelf/ResearchShelf" "$@"
APPRUN
chmod +x "$appdir/AppRun"

arch="$(uname -m)"
ARCH="$arch" APPIMAGE_EXTRACT_AND_RUN=1 "$tool" --runtime-file "$runtime" "$appdir" \
  "$root/dist/ResearchShelf-$version-linux-$arch.AppImage"
tar -C "$root/dist" -czf "$root/dist/ResearchShelf-$version-linux-$arch.tar.gz" ResearchShelf
