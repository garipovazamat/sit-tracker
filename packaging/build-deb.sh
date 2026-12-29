#!/usr/bin/env bash
# Собирает dist/sit-tracker_<версия>_amd64.deb. Внутри всё своё: Python, библиотеки и модели.
# Нужны uv, dpkg-deb и интернет.
set -euo pipefail
umask 022
cd "$(dirname "$0")/.."

version=$(uv version --short)
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
package=$build/package
app=$package/opt/sit-tracker
site=$app/lib/python3.12/site-packages
python=$app/bin/python3.12

echo "Python и библиотеки"
uv python install --quiet --no-bin --install-dir "$build/python" 3.12
mkdir -p "$package/opt"
mv "$build"/python/cpython-3.12.*/ "$app"
uv export --quiet --frozen --no-dev --no-emit-project --output-file "$build/requirements.txt"
uv build --quiet --wheel --out-dir "$build/wheel"
rm -rf "$site"/pip*
# Копии, а не ссылки: иначе правка файла в пакете испортила бы кэш uv.
uv pip install --quiet --python "$python" --break-system-packages --link-mode copy \
    --requirements "$build/requirements.txt"
uv pip install --quiet --python "$python" --break-system-packages --link-mode copy --no-deps \
    "$build"/wheel/*.whl

echo "Лишнее"
rm -rf "$app"/{BUILD,include,share} "$app"/lib/{pkgconfig,itcl*,tcl*,thread*,tk*,libtcl*} \
    "$app"/lib/python3.12/{ensurepip,idlelib,lib2to3,pydoc_data,tkinter,turtledemo} \
    "$app"/lib/python3.12/lib-dynload/_tkinter*
find "$app/bin" -mindepth 1 ! -name python3.12 -delete
# Программе нужны четыре модуля Qt из нескольких десятков.
find "$site/PySide6" -mindepth 1 -maxdepth 1 ! -name '_*' ! -name support ! -name Qt \
    ! -name 'libpyside6.abi3.*' ! -name 'Qt*.abi3.so' -exec rm -rf {} +
find "$site/PySide6" -maxdepth 1 -name 'Qt*.abi3.so' \
    ! -name QtCore.abi3.so ! -name QtDBus.abi3.so ! -name QtGui.abi3.so ! -name QtWidgets.abi3.so \
    -delete
qt=$site/PySide6/Qt
find "$qt" -mindepth 1 -maxdepth 1 ! -name lib ! -name plugins ! -name translations -exec rm -rf {} +
find "$qt/translations" -type f ! -name qtbase_ru.qm -delete
find "$qt/plugins" -mindepth 1 -maxdepth 1 ! -name iconengines ! -name imageformats \
    ! -name platforminputcontexts ! -name platforms ! -name platformthemes ! -name styles \
    ! -name 'wayland-*' ! -name xcbglintegrations -exec rm -rf {} +
rm -rf "$qt"/plugins/{wayland-graphics-integration-server,imageformats/libqpdf.so} \
    "$qt"/plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so
find "$qt/plugins/platforms" -type f ! -name 'libqxcb.so' ! -name 'libqwayland*' \
    ! -name libqoffscreen.so -delete
# Остаются только библиотеки Qt, от которых зависит оставленное выше.
find "$site"/{PySide6,shiboken6} -name '*.so*' ! -path "$qt/lib/*" -exec ldd {} + |
    grep -oE '^\s+lib(Qt6|icu)[^ ]+' | tr -d '\t ' | sort -u >"$build/needed"
find "$qt/lib" -mindepth 1 -maxdepth 1 | grep -vFf <(sed 's|^|/|' "$build/needed") | xargs rm -rf

echo "Модели"
"$python" -I - "$app/models" <<'PY'
import sys
from pathlib import Path

from sit_tracker.models import fetch
from sit_tracker.setup_cmd import MODELS

for model in MODELS:
    fetch(model, Path(sys.argv[1]))
PY

echo "Запуск, ярлык и лицензии"
cat >"$app/bin/sit-tracker" <<'PY'
#!/opt/sit-tracker/bin/python3.12 -I
import sys

from sit_tracker.__main__ import main

sys.exit(main())
PY
chmod 755 "$app/bin/sit-tracker"
mkdir -p "$package"/usr/{bin,share/applications,share/doc/sit-tracker}
ln -s /opt/sit-tracker/bin/sit-tracker "$package/usr/bin/sit-tracker"
"$python" -I -c '
from sit_tracker.setup_cmd import SHORTCUT
from sit_tracker.ui.texts import APP_NAME
print(SHORTCUT.format(name=APP_NAME, command="sit-tracker"), end="")
' >"$package/usr/share/applications/sit-tracker.desktop"
cat packaging/copyright LICENSE >"$package/usr/share/doc/sit-tracker/copyright"
# Папка программы принадлежит root, поэтому скомпилировать модули при запуске Python не сможет.
"$python" -m compileall -q -f -j 0 -s "$package" -p / "$app/lib"

mkdir "$package/DEBIAN"
sed "s/@version@/$version/; s/@size@/$(du -sk "$package" | cut -f1)/" packaging/control \
    >"$package/DEBIAN/control"
chmod -R go-w "$package"
mkdir -p dist
echo "Пакет"
dpkg-deb --root-owner-group -Zxz --build "$package" "dist/sit-tracker_${version}_amd64.deb"
