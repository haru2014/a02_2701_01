# Windows 실행 별칭을 피하고 설치된 Python 3.10 이상으로 가계부를 실행한다.
# 모든 인자는 Python CLI에 그대로 전달한다. 기준 폴더는 이 프로젝트이다.
$ErrorActionPreference = 'Stop'
# 일반 설치 경로와 PATH에서 실행 후보를 모은다. 시스템 PATH 설정 자체는 변경하지 않는다.
$budgetPythonCandidates = @()
if ($env:LOCALAPPDATA) {
    $budgetPythonCandidates += Join-Path $env:LOCALAPPDATA 'Python\bin\python.exe'
    $budgetLegacyRoot = Join-Path $env:LOCALAPPDATA 'Programs\Python'
    if (Test-Path -LiteralPath $budgetLegacyRoot) {
        $budgetPythonCandidates += Get-ChildItem -Path (Join-Path $budgetLegacyRoot '*\python.exe') -File -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName
    }
}
$budgetPythonCandidates += Get-Command python.exe, python3.exe -All -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
$budgetPythonExecutable = $null
foreach ($budgetPythonCandidate in ($budgetPythonCandidates | Select-Object -Unique)) {
    # Microsoft Store 실행 별칭은 실제 인터프리터가 아니거나 접근이 막힐 수 있어 제외한다.
    if ($budgetPythonCandidate -like '*\Microsoft\WindowsApps\*') {
        continue
    }
    if (-not (Test-Path -LiteralPath $budgetPythonCandidate -PathType Leaf)) {
        continue
    }
    try {
        # 파일 존재만으로 판단하지 않고 실제 실행 여부와 지원 Python 버전을 함께 확인한다.
        & $budgetPythonCandidate -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>$null
        if ($LASTEXITCODE -eq 0) {
            $budgetPythonExecutable = $budgetPythonCandidate
            break
        }
    } catch {
        continue
    }
}
if (-not $budgetPythonExecutable) {
    Write-Error '실행 가능한 Python 3.10 이상을 찾지 못했습니다. Python 설치와 실행 경로를 확인하세요.' -ErrorAction Continue
    exit 1
}
$budgetApplicationExitCode = 1
# 실행 기준을 프로젝트 루트로 맞추고, 끝나면 호출자의 작업 폴더를 복원한다.
Push-Location -LiteralPath $PSScriptRoot
try {
    # @args로 받은 옵션을 그대로 넘기고 Python의 종료 코드를 즉시 보관한다.
    & $budgetPythonExecutable -m budget_app @args
    $budgetApplicationExitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $budgetApplicationExitCode
