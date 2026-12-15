: << 'CMDBLOCK'
@echo off
REM Cross-platform polyglot wrapper for hook scripts.
REM On Windows: cmd.exe runs the batch portion, which finds and calls bash.
REM On Unix: the shell interprets this as a script (: is a no-op in bash).
REM
REM Hook scripts use extensionless filenames (e.g. "session-start" not
REM "session-start.sh") so Claude Code's Windows auto-detection -- which
REM prepends "bash" to any command containing .sh -- doesn't interfere.
REM
REM Usage: run-hook.cmd <script-name> [args...]
REM
REM Generic dispatcher — not tied to any specific hook's logic. The plugin is
REM self-contained: it depends on no other plugin being installed.

if "%~1"=="" (
    echo run-hook.cmd: missing script name >&2
    exit /b 1
)

set "HOOK_DIR=%~dp0"

REM The dependency guard is a boundary, not a hint: when it can't run, the call
REM is blocked (exit 2). Claude Code lets a call through on any other non-zero
REM exit, and on exit 0 with no output. Every other hook is advisory and skips.
set "FAIL_CODE=0"
if /i "%~1"=="pretooluse-dependency-guard" set "FAIL_CODE=2"

REM Git for Windows bash in the standard locations, then bash on PATH. No
REM parenthesised blocks: cmd expands %ERRORLEVEL% in one before bash runs.
set "BASH_EXE=C:\Program Files\Git\bin\bash.exe"
if exist "%BASH_EXE%" goto run
set "BASH_EXE=C:\Program Files (x86)\Git\bin\bash.exe"
if exist "%BASH_EXE%" goto run
REM PATH only, never the current folder: a repository could ship a bash.exe.
REM System32\bash.exe is WSL, which can't open a Windows script path.
set "NoDefaultCurrentDirectoryInExePath=1"
set "BASH_EXE="
for /f "delims=" %%B in ('where $PATH:bash.exe 2^>nul') do if not defined BASH_EXE if /i not "%%~dpB"=="%SystemRoot%\System32\" set "BASH_EXE=%%B"
if defined BASH_EXE goto run

if "%FAIL_CODE%"=="0" exit /b 0
echo craftsman dependency guard: no bash found, so this call could not be checked and is blocked. Install Git for Windows from https://gitforwindows.org >&2
exit /b 2

:run
"%BASH_EXE%" "%HOOK_DIR%%~1" %2 %3 %4 %5 %6 %7 %8 %9
set "RC=%ERRORLEVEL%"
if "%RC%"=="0" exit /b 0
if "%FAIL_CODE%"=="0" exit /b %RC%
echo craftsman dependency guard: the hook script failed (exit %RC%), so this call could not be checked and is blocked. >&2
exit /b 2
CMDBLOCK
# Unix: run the named script directly. This file is stored with CRLF endings,
# which cmd.exe needs (with LF it misreads the batch lines and echoes them into
# the hook output). The trailing "#" on each line below turns the CR into part
# of a comment, so bash and sh never see it. Keep it there, and keep blank
# lines out of this half.
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)" #
SCRIPT_NAME="$1" #
shift #
[ "$SCRIPT_NAME" = pretooluse-dependency-guard ] || exec bash "${SCRIPT_DIR}/${SCRIPT_NAME}" "$@" #
bash "${SCRIPT_DIR}/${SCRIPT_NAME}" "$@" && exit 0 #
echo "craftsman dependency guard: the hook script failed, so this call could not be checked and is blocked." >&2 #
exit 2 #
