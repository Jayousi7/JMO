#!/usr/bin/env bash
# Turn dist/JMO into the single file dist/JMO-x86_64.AppImage. Run tools/build_app.py first.
set -euo pipefail
cd "$(dirname "$0")/.."
get() { # url, sha256, file
    [ -f "$3" ] || curl -sfL --retry 3 -o "$3" "$1"
    echo "$2  $3" | sha256sum -c --quiet -
}
hub=https://github.com/AppImage
get $hub/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage \
    ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0 build/appimagetool
get $hub/type2-runtime/releases/download/20251108/runtime-x86_64 \
    2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d build/runtime
chmod +x build/appimagetool
dir=build/JMO.AppDir
rm -rf "$dir"
mkdir -p "$dir"
cp -a dist/JMO "$dir/app"
ln -s app/JMO "$dir/AppRun"
cp build/jmo.png "$dir/jmo.png"
printf '%s\n' '[Desktop Entry]' Type=Application Name=JMO Exec=JMO Icon=jmo \
    'Comment=A pixel-art robot for your desktop' 'Categories=Utility;' >"$dir/jmo.desktop"
ARCH=x86_64 build/appimagetool --appimage-extract-and-run --no-appstream \
    --runtime-file build/runtime "$dir" dist/JMO-x86_64.AppImage
