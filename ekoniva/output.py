"""Замена выгрузок последнего успешного прогона."""

import json
import shutil
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

RUN_FILES = {
    "measurements.csv", "exposure.csv", "scenario.json", "alerts.csv", "statuses.csv",
}
DERIVED_FILES = {
    "truth.csv", "windows.csv", "evaluation/metrics.json", "evaluation/matches.csv",
    "evaluation/matches_within_event.csv",
}


def snapshot(out: Path):
    if out.is_symlink() or (out.exists() and not out.is_dir()):
        raise ValueError(f"Путь выгрузки должен быть обычной папкой: {out}")
    files = {}
    for path in out.rglob("*"):
        name = path.relative_to(out).as_posix()
        if path.is_symlink():
            raise ValueError(f"В папке выгрузки есть символическая ссылка: {path}")
        if name == "evaluation" and path.is_dir():
            continue
        if not path.is_file() or name not in RUN_FILES | DERIVED_FILES:
            raise ValueError(f"В папке выгрузки есть посторонний файл или каталог: {path}")
        stat = path.stat()
        files[name] = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
    if files:
        complete = RUN_FILES <= files.keys()
        if complete and "truth.csv" not in files:
            scenario = json.loads((out / "scenario.json").read_text(encoding="utf-8"))
            complete = scenario.get("evaluation") == "unlabeled"
        if not complete:
            raise ValueError(f"В папке нет полного набора файлов прогона: {out}")
    elif out.exists() and any(out.iterdir()):
        raise ValueError(f"В папке нет файлов предыдущего прогона: {out}")
    return files


@contextmanager
def regenerate(out: Path):
    out.parent.mkdir(parents=True, exist_ok=True)
    lock = out.with_name(f".{out.name}.lock")
    try:
        lock.mkdir()
    except FileExistsError as error:
        raise ValueError(f"Папка выгрузки занята другим прогоном: {lock}") from error

    previous = lock / "previous"
    try:
        before = snapshot(out)
        with TemporaryDirectory(prefix=f".{out.name}-", dir=out.parent) as staging:
            pending = Path(staging) / "next"
            yield pending
            if not RUN_FILES <= snapshot(pending).keys():
                raise ValueError("Прогон не сформировал полный набор выгрузок")
            if snapshot(out) != before:
                raise ValueError(f"Файлы в папке выгрузки изменились во время прогона: {out}")

            if out.exists():
                out.rename(previous)
            try:
                pending.rename(out)
            except BaseException:
                if previous.exists():
                    previous.rename(out)
                raise
            if previous.exists():
                shutil.rmtree(previous)
    finally:
        if not previous.exists():
            lock.rmdir()
