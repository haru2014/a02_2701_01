# Windows 실행 별칭을 피하고 설치된 Python 3.10 이상으로 가계부를 실행한다.
# 모든 인자는 Python CLI에 그대로 전달한다. 기준 폴더는 이 프로젝트이다.
$ErrorActionPreference = 'Stop'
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
    if ($budgetPythonCandidate -like '*\Microsoft\WindowsApps\*') {
        continue
    }
    if (-not (Test-Path -LiteralPath $budgetPythonCandidate -PathType Leaf)) {
        continue
    }
    try {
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
Push-Location -LiteralPath $PSScriptRoot
try {
    & $budgetPythonExecutable -m budget_app @args
    $budgetApplicationExitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $budgetApplicationExitCode
