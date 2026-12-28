# 나만의 용돈 기입장

Python 표준 라이브러리로 만든 콘솔 가계부입니다. 거래 추가·조회·검색·수정·삭제, 월별 요약, 예산과 카테고리 관리, CSV 가져오기·내보내기를 제공합니다. 보너스 기능인 ZIP 백업·월별 반복 내역·표 정렬·원자적 저장도 구현했습니다. 내부 데이터는 JSONL 파일 4개에 영구 저장합니다.

## 실행 환경과 시작 방법

- Python 3.10 이상
- 외부 패키지 설치 불필요
- 아래 명령은 `budget_app/`이 있는 프로젝트 루트에서 실행

```powershell
python --version
python -m budget_app -help
python -m budget_app category list
python -m budget_app add
python -m budget_app list -limit 20
```

Windows에서 `python`이 Microsoft Store 실행 별칭으로 연결되어 실행되지 않으면 함께 제공한 실행기를 사용합니다. 설치된 Python을 찾아 실행하며 시스템 PATH나 실행 별칭 설정을 바꾸지 않습니다.

```powershell
.\run.ps1 -help
.\run.ps1 category list
.\run.ps1 add
.\run.ps1 list -limit 20
```

`run.ps1`은 프로젝트 폴더를 기준으로 실행합니다. `python -m budget_app`을 직접 사용할 때 기본 저장 경로는 현재 작업 폴더의 `./data`입니다.

## 샘플 데이터로 빠르게 확인

실제 사용 데이터와 분리한 `demo_data`에 예제 거래 3건을 등록합니다.

```powershell
.\run.ps1 -data-dir ./demo_data import -from ./examples/import_sample.csv
.\run.ps1 -data-dir ./demo_data list
.\run.ps1 -data-dir ./demo_data budget set -month 2024-01 -amount 18000
.\run.ps1 -data-dir ./demo_data summary -month 2024-01 -top 3
```

수입 100,000원, 지출 20,000원, 잔액 80,000원, 예산 사용률 111.1%, 초과 금액 2,000원이 표시됩니다. 같은 CSV를 다시 가져오면 신규 거래가 중복 등록되므로 이 합계를 확인할 때는 새 저장 폴더를 사용합니다.

## 명령과 옵션

기본 옵션 표기는 `-limit`처럼 단일 하이픈입니다. `--limit` 형태도 같은 기능으로 지원합니다. 모든 명령과 하위 명령에서 `-h`, `-help`, `--help`를 사용할 수 있습니다. 옵션 이름 축약은 허용하지 않습니다.

저장 경로를 바꾸는 전역 옵션 `-data-dir`는 **명령 앞**에 둡니다.

```powershell
python -m budget_app -data-dir ./demo_data list -limit 3
python -m budget_app update -help
python -m budget_app budget set -help
```

| 명령 | 예시 | 설명 |
| --- | --- | --- |
| 거래 추가 | `add` | 대화형 입력 후 생성된 ID 출력 |
| 목록 | `list -limit 20` | 최신순, 기본 20건 |
| 검색 | `search -from 2024-01-01 -to 2024-01-31 -category food -type expense -q 점심 -tag meal` | 지정한 조건을 모두 만족하는 거래 |
| 요약 | `summary -month 2024-01 -top 3` | 합계·잔액·카테고리 지출 TOP N·예산 |
| 예산 설정 | `budget set -month 2024-01 -amount 18000` | 해당 월 예산 저장 또는 갱신 |
| 예산 조회 | `budget show -month 2024-01` | 설정된 예산 또는 미설정 안내 |
| 카테고리 | `category add`, `category list`, `category remove` | 추가·삭제 이름은 대화형 입력 |
| 수정 | `update -id 실제ID -amount 18000 -memo 수정한메모` | 전달한 필드만 변경 |
| 삭제 | `delete -id 실제ID` | ID에 해당하는 거래만 삭제 |
| 가져오기 | `import -from ./examples/import_sample.csv` | 전체 검증 후 일괄 등록 |
| 내보내기 | `export -out ./exports/january.csv -month 2024-01` | 지정한 월의 CSV 생성 |
| 백업 | `backup` / `backup -out ./backups` | 데이터와 반복 규칙의 타임스탬프 ZIP |
| 반복 내역 | `recurring add/list/remove/generate` | 규칙 등록·조회·제거·대상 월 거래 생성 |

예시 앞에 `python -m budget_app` 또는 `.\run.ps1`을 붙여 실행합니다. `실제ID`는 목록이나 추가 성공 메시지의 UUID로 바꿉니다.

### 대화형 거래 추가

```text
등록 카테고리: etc, food, rent, salary, transport
날짜(YYYY-MM-DD): 2024-01-15
타입(income/expense): expense
카테고리: food
금액(양수 정수): 15000
메모(선택): 점심
태그(쉼표 구분, 생략 가능): meal,weekday
[저장 완료] id=생성된-UUID
```

날짜·타입·카테고리·금액·태그 입력 오류는 해당 필드를 다시 입력받습니다. 메모와 태그는 빈 입력을 허용합니다. 입력 중 `Ctrl+C` 또는 입력 종료로 취소하면 해당 거래를 저장하지 않고 종료 코드 130을 반환합니다.

### 옵션 기반 수정

`update`는 옵션 방식으로 고정되어 있습니다. 지정하지 않은 필드는 유지하고, ID와 최초 생성 시각은 변경하지 않습니다.

```powershell
python -m budget_app update -id 실제ID -date 2024-01-21 -type expense -category food -amount 18000
python -m budget_app update -id 실제ID -memo "친구와 점심" -tags "meal,friend"
python -m budget_app update -id 실제ID -clear-memo -clear-tags
```

태그 수정은 전체 교체입니다. `-memo`와 `-clear-memo`, `-tags`와 `-clear-tags`는 각각 함께 사용할 수 없습니다. 변경 필드가 없거나 ID가 존재하지 않으면 오류로 종료합니다.

## 입력·검색·집계 규칙

- 날짜는 실제 존재하는 `YYYY-MM-DD`, 월은 `YYYY-MM` 형식만 허용합니다.
- 거래 금액과 예산은 0보다 큰 원 단위 정수입니다. 지출도 양수로 저장하고 타입으로 구분합니다.
- 카테고리는 앞뒤 공백 제거 후 등록 이름과 정확히 일치해야 합니다. 기본값은 `salary`, `food`, `transport`, `rent`, `etc`입니다.
- 사용 중인 카테고리와 마지막 카테고리는 삭제할 수 없습니다. 거래를 먼저 수정하거나 삭제해야 합니다.
- 태그는 쉼표로 나누고 공백·빈 항목·중복을 제거합니다. 개별 태그 안에는 쉼표를 넣을 수 없습니다.
- 최신순은 거래 날짜 → UTC 최초 생성 시각 → ID 내림차순입니다. 날짜를 수정하면 정렬 위치도 바뀝니다.
- 검색 날짜 범위는 양끝을 포함하며 한쪽 날짜만 지정해도 됩니다. 조건은 AND로 결합합니다.
- `-q`는 메모의 대소문자를 무시하는 부분 검색, `-tag`는 태그 하나의 정확한 일치입니다.
- 요약 TOP N은 지출만 집계하며, 같은 금액이면 카테고리 이름 오름차순입니다. 기본 N은 5입니다.
- 예산 사용률은 총지출/예산×100입니다. 지출이 예산보다 클 때만 초과 경고를 표시합니다.
- 거래 없는 달은 “데이터 없음”과 0원 합계를 표시하며, 예산이 있으면 사용률 0%도 표시합니다.

## 저장 파일과 구조

```text
data/
├── transactions.jsonl   # 최신순 거래
├── categories.jsonl     # 카테고리
├── budgets.jsonl        # 월별 예산
├── recurring.jsonl      # 월별 반복 규칙
├── backups/             # backup 명령으로 생성한 ZIP
└── logs/
    └── app.log          # 명령명, 종료 코드, 처리 건수, 소요 시간
```

새 저장 폴더에서는 4개 파일과 기본 카테고리를 자동 생성합니다. 거래·예산·반복 규칙 파일은 비어 있어도 정상입니다. 도움말만 실행하면 파일을 생성하지 않습니다. 기존 필수 데이터 파일 3개가 일부 누락되었거나 거래·규칙이 있는데 카테고리가 비어 있으면 복구 안내 후 중단합니다.

필수 미션 버전의 저장 폴더도 그대로 사용할 수 있습니다. `recurring.jsonl`이 없으면 기존 파일을 유지하면서 빈 반복 규칙 파일을 추가합니다. 이후 이 파일을 분실한 경우도 자동으로 빈 파일이 생성되므로 규칙까지 보존하려면 ZIP 백업에서 함께 복원합니다.

JSONL은 UTF-8이며 한 줄에 JSON 객체 하나입니다. 다음은 각 파일의 레코드 예시입니다.

```json
{"id":"생성된-UUID","type":"expense","date":"2024-01-15","amount":15000,"category":"food","memo":"점심","tags":["meal"],"created_at":"2024-01-15T03:00:00.000000+00:00"}
```

```json
{"name":"food"}
```

```json
{"month":"2024-01","amount":18000}
```

`recurring.jsonl`에는 `id`, `name`, `day`, `type`, `category`, `amount`, `memo`, `tags`, `created_at`을 가진 규칙을 저장합니다. `day`는 매월 1~31일의 기준일입니다.

## 보너스: 월별 반복 내역

```powershell
.\run.ps1 -data-dir ./demo_data recurring add
.\run.ps1 -data-dir ./demo_data recurring list
```

추가 입력 예시:

```text
반복 내역 이름: 월세
매월 날짜(1~31): 31
타입(income/expense): expense
카테고리: rent
금액(양수 정수): 50000
메모(선택): 자동 월세
태그(쉼표 구분, 생략 가능): fixed
```

```powershell
.\run.ps1 -data-dir ./demo_data recurring generate -month 2024-02
.\run.ps1 -data-dir ./demo_data recurring generate -month 2024-02
.\run.ps1 -data-dir ./demo_data list
.\run.ps1 -data-dir ./demo_data recurring remove -id 실제규칙ID
```

- `generate`를 실행한 대상 월에 등록된 모든 규칙의 거래를 생성합니다. 31일이 없는 달은 말일에 생성하며, 위 규칙은 2024-02-29에 적용됩니다.
- 규칙 이름은 중복할 수 없고, 카테고리는 먼저 등록되어 있어야 합니다. 규칙이 사용하는 카테고리도 삭제를 막습니다.
- 규칙 ID와 대상 월로 동일한 거래 UUID를 결정하므로 같은 월을 다시 생성하면 기존 거래를 건너뜁니다. 출력은 `generated=N, skipped=N`입니다.
- 생성된 거래의 날짜·금액을 수정해도 ID가 유지되므로 같은 규칙·월은 건너뜁니다. 해당 거래를 삭제한 뒤 같은 월을 생성하면 다시 등록됩니다.
- 규칙을 제거해도 이미 생성된 거래는 유지됩니다. 제거한 규칙은 다음 생성부터 적용하지 않습니다.
- 한 번의 생성에 포함된 거래는 임시 파일에서 모두 준비한 뒤 한 번에 반영합니다. 검증·저장 실패 때 일부 규칙만 등록하지 않습니다.
- CSV 교환은 ID를 새로 발급합니다. 반복 규칙과 생성된 거래 ID를 함께 보존하여 복원하려면 ZIP 백업을 사용합니다.

## 보너스: 백업과 복원

```powershell
.\run.ps1 -data-dir ./demo_data backup
.\run.ps1 -data-dir ./demo_data backup -out ./backups
```

기본 위치는 데이터 폴더의 `backups/`입니다. UTC 타임스탬프와 고유 접미사가 붙은 `backup-날짜T시각Z-접미사.zip`을 생성합니다. 쓰기 잠금 안에서 데이터 4개를 함께 보관하므로 프로그램의 다른 변경 작업과 섞이지 않습니다. ZIP에는 JSONL 4개와 생성 시각·파일 목록을 담은 `manifest.json`이 있으며 로그·잠금·이전 백업은 포함하지 않습니다. 임시 ZIP을 완성한 뒤 공개하고, 실패하면 불완전한 백업을 남기지 않습니다.

복원은 새 폴더에 풀어 기존 데이터와 분리하여 확인합니다.

```powershell
$archive = Get-ChildItem ./demo_data/backups/backup-*.zip | Sort-Object LastWriteTime -Descending | Select-Object -First 1
$restoreDir = ".verification/restored-" + (Get-Date -Format "yyyyMMdd-HHmmss")
Expand-Archive -LiteralPath $archive.FullName -DestinationPath $restoreDir
.\run.ps1 -data-dir $restoreDir list
.\run.ps1 -data-dir $restoreDir recurring list
```

## 보너스: 표 출력

거래 목록·검색·수정 결과·반복 규칙·지출 TOP을 열에 맞춰 표시합니다. 한글과 전각 문자의 폭을 고려하고 금액을 오른쪽 정렬합니다. 긴 메모·카테고리·태그·규칙 이름은 화면에서 `...`로 줄이며 저장 데이터는 바꾸지 않습니다. ID와 금액은 자르지 않고 필요하면 열 폭을 늘립니다.

거래 목록과 검색은 최대 50건씩 묶어서 표를 출력하고 묶음마다 헤더를 반복합니다. 따라서 표 너비를 계산하기 위해 거래 전체를 메모리에 적재하지 않습니다. 전체 메모·태그는 CSV나 저장 파일에서 확인할 수 있습니다.

## CSV 스키마와 교환 정책

| 열 | 필수 | 형식 |
| --- | --- | --- |
| `date` | Y | YYYY-MM-DD |
| `type` | Y | income / expense |
| `category` | Y | 등록된 카테고리 |
| `amount` | Y | 양수 정수, 천 단위 쉼표 없음 |
| `memo` | N | 문자열, 기본값 빈 문자열 |
| `tags` | N | 쉼표로 구분한 문자열, 기본값 빈 목록 |

내보내기는 항상 위의 6개 열을 순서대로 출력합니다. 가져오기는 선택 열을 생략할 수 있고 필수 열 누락·중복 헤더·알 수 없는 열을 거부합니다. 출력은 UTF-8이며 입력은 UTF-8과 UTF-8 BOM을 지원합니다.

```csv
date,type,category,amount,memo,tags
2024-01-15,expense,food,15000,점심,"meal,weekday"
```

쉼표가 들어간 메모·태그는 CSV 따옴표로 감쌉니다. 따옴표와 줄바꿈도 표준 `csv` 모듈로 처리합니다. 모든 행이 유효해야 저장하며 한 행이라도 오류이면 반영은 0건입니다. 미등록 카테고리는 `category add`로 먼저 등록합니다.

가져오기는 항상 새로운 UUID와 생성 시각을 발급합니다. 같은 파일을 반복해서 가져오면 중복 등록됩니다. 왕복 변환 시 날짜·타입·카테고리·금액·메모·태그는 유지되고 ID·생성 시각은 새 값이 됩니다.

내보내기는 `-month` 또는 `-from`과 `-to`의 완전한 기간 중 한 방식이 필수입니다. 월과 기간은 함께 사용할 수 없습니다. 출력 폴더는 미리 만들고 기존 출력 파일과 내부 저장 파일은 덮어쓰지 않습니다.

```powershell
New-Item -ItemType Directory -Force exports | Out-Null
python -m budget_app export -out ./exports/january.csv -month 2024-01
python -m budget_app export -out ./exports/period.csv -from 2024-01-10 -to 2024-01-20
python -m budget_app import -from ./examples/import_sample.csv
```

결과가 없으면 헤더만 있는 CSV를 생성하고 0건을 표시합니다.

## 스트리밍과 안전한 저장

`TransactionRepository.iter_transactions()`는 한 줄씩 읽어 `yield`합니다. 거래 파일의 정렬을 유지하므로 목록은 N건만 읽고 종료하며 검색도 결과 전체를 메모리에 모으지 않습니다. 요약은 카테고리별 합계만 누적합니다.

거래 추가·수정·삭제는 원본을 순차적으로 읽어 새 파일을 만드므로 거래 수에 비례하는 시간이 걸립니다. CSV 가져오기는 1,000건 단위로 정렬하고 최대 32개 임시 조각을 여러 단계로 병합하여 메모리와 열린 파일 수를 제한합니다.

변경 작업은 `.write.lock`으로 충돌을 막고, 같은 폴더의 임시 파일에 기록한 뒤 `flush()`·`os.fsync()`·핸들 닫기를 거쳐 `os.replace()`로 교체합니다. 오류가 나면 기존 파일을 보존합니다. 원자성은 파일 하나의 교체 단위이며, 여러 데이터 파일을 동시에 바꾸는 트랜잭션은 제공하지 않습니다.

실행 기록은 `@command_guard` 데코레이터에서 처리합니다. 거래 메모와 태그를 로그에 기록하지 않고, 로그 쓰기 실패도 완료된 거래 저장 결과를 바꾸지 않습니다.

### 오류와 복구

| 종료 코드 | 의미 |
| --- | --- |
| 0 | 정상·도움말·검색 결과 없음 |
| 2 | 잘못된 입력·옵션·없는 ID 등 사용 오류 |
| 1 | 파일 접근·손상·저장 등 실행 오류 |
| 130 | 입력 취소 |

오류는 표준 오류 출력에 원인과 해결 힌트를 표시하며 화면에 스택트레이스를 출력하지 않습니다.

- **파일 손상·누락**: 원본을 보관하고, 같은 시점에 보관한 데이터 파일 4개를 ZIP에서 새 폴더로 복원합니다. 새로 시작하려면 다른 `-data-dir` 경로를 사용합니다.
- **남은 잠금**: `.write.lock`의 PID를 확인하고 해당 가계부 프로세스가 종료되었는지 확인합니다. 실행 중인 변경 작업이 없을 때만 그 데이터 폴더의 `.write.lock`을 제거합니다. 프로그램은 잠금을 자동 삭제하여 다른 작업을 침범하지 않습니다.
- **권한·디스크 오류**: 저장 경로·여유 공간을 확인하고 파일을 열어 둔 프로그램을 닫은 뒤 다시 실행합니다.
- **강제 종료 후 임시 파일**: 실행 중인 작업이 없고 원본이 정상인지 확인한 후 해당 데이터 폴더의 남은 `.tmp` 또는 `.import-*`만 정리합니다.

## 테스트

```powershell
python -m unittest discover -s tests -v
```

Windows 실행 별칭 문제가 있으면 설치된 인터프리터를 직접 사용합니다.

```powershell
& "$env:LOCALAPPDATA\Python\bin\python.exe" -X utf8 -m unittest discover -s tests -v
```

테스트는 임시 폴더에서 동작하며 실제 `data/`를 사용하지 않습니다. 필수 기능에 더해 백업 복원·백업 실패 정리, 반복 생성·중복 방지·윤년·기존 파일 호환, 한글 표 정렬과 50건 단위 출력까지 검증합니다. 보너스 포함 전체 85개 테스트가 통과했습니다. `STREAMING_METRICS`는 `tracemalloc`으로 측정한 Python 할당 메모리의 최대치이며 프로세스 전체 메모리와는 구분됩니다.

## 모듈과 학습 포인트

| 모듈 | 책임 |
| --- | --- |
| `models.py`, `validators.py` | dataclass, 타입 계약, 공통 입력 검증 |
| `repositories.py` | 제너레이터, JSONL, 잠금, 원자적 교체 |
| `services.py` | 거래·카테고리·예산 규칙과 집계 |
| `csv_io.py` | CSV 스키마, 외부 병합 정렬, 일괄 반영 |
| `backups.py` | 쓰기 잠금 안에서 ZIP 백업, 완성 후 공개 |
| `cli.py`, `formatters.py` | 명령 파싱, 대화형 입력, 화면 구성 |
| `decorators.py`, `errors.py` | 공통 예외·로그·시간 측정 |

호출은 CLI → 서비스 → 저장소 방향입니다. 서비스와 저장소는 `input()`이나 화면 출력에 의존하지 않습니다. 제너레이터는 필요한 레코드만 소비하고, 데코레이터는 공통 처리를 분리하며, 타입 힌트는 모듈 사이의 입출력 계약을 드러냅니다.

기획 자료: [미션 수행 기획서](./미션_수행_기획서.md), [단계별 실행 가이드](./미션_단계별_실행_가이드.md). 최초 필수 검증은 [미션 수행 결과](./미션_수행_결과.md), 최신 검증은 [보너스 수행 결과](./보너스_수행_결과.md)에 기록했습니다. 개념 복습은 [미션 학습 정리](./미션_학습_정리.md)를 참고하세요.
