"""파일들을 같은 시점의 ZIP으로 보관하고 완성된 백업만 공개한다."""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from .errors import StorageError, ValidationError
from .repositories import DataDirectory, storage_error, write_lock


def create_backup(directory: DataDirectory, output_dir: Path | None = None) -> Path:
    temporary: Path | None = None
    destination = output_dir if output_dir is not None else directory.root / "backups"
    try:
        destination = destination.expanduser().resolve()
        with write_lock(directory.root):
            # 복사가 끝날 때까지 다른 가계부 변경 작업을 막아 4개 파일의 시점이 섞이지 않게 한다.
            destination.mkdir(parents=True, exist_ok=True)
            created_at = datetime.now(timezone.utc)
            # UTC 시각으로 구분하고 같은 시각의 요청에도 고유 접미사로 다른 이름을 사용한다.
            filename = f"backup-{created_at.strftime('%Y%m%dT%H%M%S%fZ')}-{uuid4().hex[:8]}.zip"
            output = destination / filename
            descriptor, temp_name = tempfile.mkstemp(prefix=".backup-", suffix=".tmp", dir=destination)
            temporary = Path(temp_name)
            with os.fdopen(descriptor, "w+b") as target:
                with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
                    for path in directory.data_paths:
                        # 업무 파일만 포함한다. 로그·잠금·이전 백업을 재귀적으로 담지 않는다.
                        # ZIP 내부에는 폴더 경로 없이 이름만 기록해 새 폴더에 복원하기 쉽게 한다.
                        archive.write(path, arcname=path.name)
                    # 복원할 파일 목록과 생성 시점을 함께 남겨 백업 구성을 확인할 수 있게 한다.
                    archive.writestr("manifest.json", json.dumps({
                        "format_version": 1, "created_at": created_at.isoformat(),
                        "files": [path.name for path in directory.data_paths],
                    }, ensure_ascii=False, indent=2))
                # ZIP의 마지막 목록까지 닫아 기록한 뒤 버퍼·파일 내용을 동기화한다.
                target.flush()
                os.fsync(target.fileno())
            try:
                # 완성된 ZIP만 공개하고, 우연히 같은 경로가 생겨도 기존 백업을 덮어쓰지 않는다.
                if os.name == "nt":
                    os.rename(temporary, output)
                else:
                    os.link(temporary, output)
            except FileExistsError as exc:
                raise ValidationError("같은 이름의 백업이 이미 존재합니다.", "backup 명령을 다시 실행하여 새 파일명을 생성하세요.") from exc
            return output
    except OSError as exc:
        raise storage_error(destination, exc) from exc
    except (ValueError, RuntimeError) as exc:
        raise StorageError(f"백업을 만들 수 없습니다: {exc}", "백업 폴더와 데이터 파일을 확인하세요.") from exc
    finally:
        if temporary is not None:
            # 복사·동기화·공개 중 오류가 난 경우 임시 ZIP을 정리한다.
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
