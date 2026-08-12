@echo off
"%~dp0K619-Perfect-Overlay.exe" --restore-only
if errorlevel 1 (
  echo Nao foi possivel restaurar o perfil. Feche o software Redragon e tente novamente.
) else (
  echo Perfil restaurado, se havia uma sessao interrompida.
)
pause
