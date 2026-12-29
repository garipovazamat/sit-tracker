"""Выполняет команду и выносит её итог в примечания прогона: annotate.py <название> <команда…>.

Журнал прогона GitHub показывает только вошедшим, а примечания — всем.
"""

import re
import subprocess
import sys

SIZE, COUNT = 4000, 10
"""Сколько знаков помещается в примечание и сколько примечаний — в шаг."""
TAIL = 80
"""Сколько последних строк показать, если команда не сказала, где её ошибки."""

name, *command = sys.argv[1:]
lines = []
with subprocess.Popen(
    command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace"
) as process:
    for line in process.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        lines.append(line)

if process.returncode:
    kind = "error"
    # Раздел с ошибками pytest пишет в конце. Если он оборвался раньше, остаются строки о тестах,
    # которые успели упасть, и то, чем вывод закончился.
    sections = [n for n, line in enumerate(lines) if re.match(r"=+ (ERRORS|FAILURES) =+$", line)]
    start = min([*sections, max(0, len(lines) - TAIL)])
    failed = [line for line in lines[:start] if re.search(r"\b(FAILED|ERROR)\b", line)]
    text = "".join([f"Код выхода {process.returncode}\n", *failed, *lines[start:]])
else:
    kind = "notice"
    text = "".join(lines[-1:])

for start in range(0, len(text), SIZE)[:COUNT]:
    part = text[start : start + SIZE].replace("%", "%25").replace("\r", "").replace("\n", "%0A")
    sys.stdout.write(f"::{kind} title={name}::{part}\n")
sys.exit(process.returncode)
