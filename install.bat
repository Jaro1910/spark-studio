@echo off
setlocal enabledelayedexpansion

echo ============================================
echo Podcast Pipeline - instalacja srodowiska
echo ============================================
echo.

set PYTHON_CMD=

py --version >nul 2>&1
if %errorlevel% == 0 (
    set PYTHON_CMD=py
    goto :found_python
)

python --version >nul 2>&1
if %errorlevel% == 0 (
    set PYTHON_CMD=python
    goto :found_python
)

echo [BLAD] Nie znaleziono Pythona w PATH (sprawdzono "py" i "python").
echo.
echo To zwykle oznacza, ze Python zainstalowany w VS Code nie jest dodany
echo do PATH systemowego (uzywanego przez cmd.exe / ten skrypt).
echo.
echo Rozwiazania:
echo   1. W VS Code: Ctrl+Shift+P -^> "Python: Select Interpreter" -^>
echo      zanotuj pelna sciezke do python.exe, a potem odpal:
echo      "<pelna_sciezka>\python.exe" -m venv venv
echo      i kontynuuj instalacje recznie wedlug README.md
echo   2. Albo doinstaluj Pythona z python.org z opcja "Add to PATH"
echo      zaznaczona podczas instalacji.
echo.
pause
exit /b 1

:found_python
echo Znaleziono Pythona: %PYTHON_CMD%
%PYTHON_CMD% --version
echo.

if exist venv\ (
    echo Folder venv\ juz istnieje - pomijam tworzenie, uzywam istniejacego.
) else (
    echo Tworze wirtualne srodowisko w venv\ ...
    %PYTHON_CMD% -m venv venv
    if !errorlevel! neq 0 (
        echo [BLAD] Nie udalo sie stworzyc venv. Sprawdz instalacje Pythona.
        pause
        exit /b 1
    )
    echo Venv stworzony.
)
echo.

echo Aktywuje venv i instaluje zaleznosci z requirements.txt ...
call venv\Scripts\activate.bat

python -m pip install --upgrade pip >nul
pip install -r requirements.txt
if !errorlevel! neq 0 (
    echo.
    echo [BLAD] Instalacja zaleznosci nie powiodla sie. Zobacz blad powyzej.
    pause
    exit /b 1
)
echo.
echo Zaleznosci zainstalowane OK.
echo.

echo ============================================
echo Sprawdzam instalacje - odpalam testy F0...
echo ============================================
echo.

pytest tests\ -v
set TEST_RESULT=%errorlevel%

echo.
echo ============================================
if %TEST_RESULT% == 0 (
    echo WSZYSTKO OK - instalacja zakonczona, testy F0 przeszly.
    echo.
    echo Srodowisko jest gotowe. Venv aktywujesz recznie kazdym razem przez:
    echo     venv\Scripts\activate.bat
) else (
    echo UWAGA - instalacja srodowiska sie powiodla, ALE testy F0 nie przeszly.
    echo Zobacz szczegoly bledow powyzej - to prawdopodobnie blad w kodzie,
    echo nie w samej instalacji. Zglos to przed kontynuowaniem prac.
)
echo ============================================
echo.
pause
exit /b %TEST_RESULT%
