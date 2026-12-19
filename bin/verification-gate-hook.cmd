@echo off
REM verification-gate-hook.cmd — Windows entry point for Claude Code plugin hooks.
REM Mirrors bin/verification-gate-hook. Falls back to "python -m verification_gate".
setlocal
set "PLUGIN_ROOT=%~dp0.."
set "HOOK_EVENT=%~1"
if "%HOOK_EVENT%"=="" (
  echo [verification-gate] ERROR: missing hook event argument 1>&2
  exit /b 0
)
shift
where verification-gate >nul 2>nul
if %ERRORLEVEL%==0 (
  verification-gate hook claude-code --event "%HOOK_EVENT%" %*
  exit /b %ERRORLEVEL%
)
where python >nul 2>nul
if %ERRORLEVEL%==0 (
  python -m verification_gate hook claude-code --event "%HOOK_EVENT%" %*
  exit /b %ERRORLEVEL%
)
echo [verification-gate] ERROR: verification-gate command not found. Install the package first. 1>&2
exit /b 0