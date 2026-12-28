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
            destination.mkdir(parents=True, exist_ok=True)
            created_at = datetime.now(timezone.utc)
            filename = f"backup-{created_at.strftime('%Y%m%dT%H%M%S%fZ')}-{uuid4().hex[:8]}.zip"
            output = destination / filename
            descriptor, temp_name = tempfile.mkstemp(prefix=".backup-", suffix=".tmp", dir=destination)
            temporary = Path(temp_name)
            with os.fdopen(descriptor, "w+b") as target:
                with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
                    for path in directory.data_paths:
                        archive.write(path, arcname=path.name)
                    archive.writestr("manifest.json", json.dumps({
                        "format_version": 1, "created_at": created_at.isoformat(),
                        "files": [path.name for path in directory.data_paths],
                    }, ensure_ascii=False, indent=2))
                target.flush()
                os.fsync(target.fileno())
            try:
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
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
