#!/usr/bin/env bash
set -euo pipefail

APP_NAME="ZOLD_ZIP"
ENTRY_SCRIPT="descompactador_truncate.py"
ARCH="x86_64"
BUILD_ROOT="build_appimage"
APPDIR="${BUILD_ROOT}/${APP_NAME}.AppDir"

rm -rf "${BUILD_ROOT}" "dist/${APP_NAME}"
mkdir -p "${APPDIR}/usr/bin" "${APPDIR}/usr/share/applications" "${APPDIR}/usr/share/icons/hicolor/256x256/apps"

# 1. Build --onedir com PyInstaller
pyinstaller \
  --noconfirm \
  --clean \
  --onedir \
  --windowed \
  --name "${APP_NAME}" \
  --collect-all customtkinter \
  --collect-all tkinterdnd2 \
  --add-data "themes:themes" \
  --add-data "assets:assets" \
  "${ENTRY_SCRIPT}"

# 2. Monta AppDir
cp -r "dist/${APP_NAME}/." "${APPDIR}/usr/bin/"
cp "assets/icon.png" "${APPDIR}/usr/share/icons/hicolor/256x256/apps/zold_zip.png"
cp "assets/icon.png" "${APPDIR}/zold_zip.png"

cat > "${APPDIR}/zold_zip.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=ZOLD ZIP
Exec=AppRun
Icon=zold_zip
Categories=Utility;Archiving;
Terminal=false
EOF
cp "${APPDIR}/zold_zip.desktop" "${APPDIR}/usr/share/applications/zold_zip.desktop"

cat > "${APPDIR}/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "${0}")")"
export PATH="${HERE}/usr/bin:${PATH}"
exec "${HERE}/usr/bin/ZOLD_ZIP" "$@"
EOF
chmod +x "${APPDIR}/AppRun"

# 3. Baixa appimagetool se não estiver no PATH
APPIMAGETOOL="${BUILD_ROOT}/appimagetool"
if command -v appimagetool >/dev/null 2>&1; then
  APPIMAGETOOL="$(command -v appimagetool)"
else
  curl -fsSL -o "${APPIMAGETOOL}" \
    "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-${ARCH}.AppImage"
  chmod +x "${APPIMAGETOOL}"
fi

ARCH="${ARCH}" "${APPIMAGETOOL}" --appimage-extract-and-run "${APPDIR}" "dist/${APP_NAME}-${ARCH}.AppImage"
echo "Gerado: dist/${APP_NAME}-${ARCH}.AppImage"