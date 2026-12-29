#!/usr/bin/env bash
# Проверяет собранный пакет в чистой системе: check-deb.sh ubuntu:24.04. Нужен docker.
# Настоящих экрана и камеры в контейнере нет: окна и камеру проверяет человек.
set -euo pipefail
cd "$(dirname "$0")/.."

docker run --rm -i -v "$PWD/dist:/dist:ro" -v "$PWD/tests/images:/images:ro" "$1" \
    bash -euo pipefail <<'E2'
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends /dist/*.deb >/dev/null 2>/tmp/apt.log ||
    { cat /tmp/apt.log; exit 1; }
echo "установлен"

if find /opt/sit-tracker -name '*.so*' -exec ldd {} + 2>/dev/null | grep 'not found' | sort -u; then
    echo "не хватает библиотек"
    exit 1
fi
echo "библиотеки на месте"

useradd --create-home user
su user -c '/opt/sit-tracker/bin/python3.12 -I -' <<'PY'
import cv2

from sit_tracker.detector import PersonDetector
from sit_tracker.setup_cmd import models_dir

detector = PersonDetector(models_dir())
assert detector.find(cv2.imread("/images/astronaut.png")[230:])[0], "человек не найден"
assert not detector.find(cv2.imread("/images/coffee.png"))[0], "чашка принята за человека"
PY
echo "человек без лица найден, чашка нет"

su user -c 'QT_QPA_PLATFORM=offscreen timeout 5 sit-tracker' 2>/tmp/run.log || true
grep -h "Программа запущена" /home/user/.local/share/sit-tracker/sit-tracker.log ||
    { cat /tmp/run.log /home/user/.local/share/sit-tracker/sit-tracker.log; exit 1; }

apt-get remove -y -qq sit-tracker >/dev/null 2>&1
test ! -e /opt/sit-tracker
test -e /home/user/.local/share/sit-tracker/journal.db
echo "удалён, журнал остался"
E2
