@echo off
REM Atalho para rodar Meccha Chameleon Tools.
REM Abra o jogo (janela/borderless, sessao solo) ANTES de clicar neste .bat.

cd /d "%~dp0"

echo Iniciando Meccha Chameleon Tools...
py -m meccha_chameleon_tools

if errorlevel 1 (
    echo.
    echo Ocorreu um erro. Confira a mensagem acima.
)

pause
