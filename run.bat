@echo off
chcp 65001 >nul
setlocal
title Dashboard Báo cáo Kinh doanh

cd /d "%~dp0"

echo ============================================================
echo   KHỞI ĐỘNG DASHBOARD BÁO CÁO KINH DOANH
echo ============================================================
echo.

:: 1. Tạo file .env từ .env.example nếu chưa tồn tại
if not exist ".env" (
    if exist ".env.example" (
        echo [INFO] Chưa có file .env, đang tạo tự động từ .env.example...
        copy /y ".env.example" ".env" >nul
    )
)

:: 2. Đọc APP_HOST và APP_PORT từ file .env (mặc định 127.0.0.1:8000)
set "APP_HOST=127.0.0.1"
set "APP_PORT=8000"
if exist ".env" (
    for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do call :parse_env_line "%%A" "%%B"
)
set "APP_HOST=%APP_HOST: =%"
set "APP_HOST=%APP_HOST:"=%"
set "APP_PORT=%APP_PORT: =%"
set "APP_PORT=%APP_PORT:"=%"

set "BROWSER_HOST=%APP_HOST%"
if "%BROWSER_HOST%"=="0.0.0.0" set "BROWSER_HOST=127.0.0.1"
set "DASHBOARD_URL=http://%BROWSER_HOST%:%APP_PORT%"

:: 3. Nếu cổng đã có server đang chạy thì mở trình duyệt luôn
netstat -ano 2>nul | findstr /r /c:":%APP_PORT% .*LISTENING" >nul 2>&1
if not errorlevel 1 (
    echo [INFO] Dashboard đang chạy sẵn tại %DASHBOARD_URL%
    echo [INFO] Đang mở trình duyệt...
    start "" "%DASHBOARD_URL%"
    echo.
    echo Nếu muốn khởi động lại, hãy đóng cửa sổ server cũ rồi chạy lại run.bat.
    pause
    exit /b 0
)

:: 4. Ưu tiên dùng môi trường ảo .venv nếu đã có sẵn
set "VENV_PYTHON=%~dp0.venv\Scripts\python.exe"
if exist "%VENV_PYTHON%" (
    "%VENV_PYTHON%" -c "import sys" >nul 2>&1
    if not errorlevel 1 (
        set "PYTHON_EXE=%VENV_PYTHON%"
        goto :check_deps
    )
)

:: 5. Tìm Python trên hệ thống (tránh stub Microsoft Store)
set "SYS_PYTHON="

py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 (
    for /f "delims=" %%I in ('py -3 -c "import sys; print(sys.executable)"') do set "SYS_PYTHON=%%I"
    goto :create_venv
)

python -c "import sys" >nul 2>&1
if not errorlevel 1 (
    for /f "delims=" %%I in ('python -c "import sys; print(sys.executable)"') do set "SYS_PYTHON=%%I"
    goto :create_venv
)

for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
    if exist "%%D\python.exe" (
        "%%D\python.exe" -c "import sys" >nul 2>&1
        if not errorlevel 1 (
            set "SYS_PYTHON=%%D\python.exe"
            goto :create_venv
        )
    )
)

for /d %%D in ("C:\Program Files\Python3*") do (
    if exist "%%D\python.exe" (
        "%%D\python.exe" -c "import sys" >nul 2>&1
        if not errorlevel 1 (
            set "SYS_PYTHON=%%D\python.exe"
            goto :create_venv
        )
    )
)

for /d %%D in ("C:\Python3*") do (
    if exist "%%D\python.exe" (
        "%%D\python.exe" -c "import sys" >nul 2>&1
        if not errorlevel 1 (
            set "SYS_PYTHON=%%D\python.exe"
            goto :create_venv
        )
    )
)

echo [LỖI] Không tìm thấy Python trên máy tính!
echo.
echo Vui lòng cài đặt Python 3.11+ theo 1 trong 2 cách:
echo   1. Mở PowerShell và chạy: winget install -e --id Python.Python.3.12
echo   2. Hoặc tải tại: https://www.python.org/downloads/
echo      (Nhớ tích chọn "Add python.exe to PATH" khi cài đặt)
echo.
echo Sau khi cài đặt xong, nhấn đúp lại file run.bat này.
pause
exit /b 1

:create_venv
echo [1/3] Đang tạo môi trường ảo (.venv) với Python:
echo       %SYS_PYTHON%
"%SYS_PYTHON%" -m venv ".venv"
if errorlevel 1 (
    echo [LỖI] Không thể tạo môi trường ảo .venv.
    pause
    exit /b 1
)
set "PYTHON_EXE=%VENV_PYTHON%"

:check_deps
:: 6. Kiểm tra và tự động cài thư viện nếu còn thiếu hoặc hỏng
"%PYTHON_EXE%" -c "import fastapi, uvicorn, jinja2, pandas, openpyxl, gspread, httpx, pydantic_settings; from dotenv import dotenv_values; from app.main import app" >nul 2>&1
if errorlevel 1 (
    echo [2/3] Đang cài đặt / kiểm tra các thư viện từ requirements.txt...
    "%PYTHON_EXE%" -m pip install -r requirements.txt
    "%PYTHON_EXE%" -c "import fastapi, uvicorn, jinja2, pandas, openpyxl, gspread, httpx, pydantic_settings; from dotenv import dotenv_values; from app.main import app" >nul 2>&1
    if errorlevel 1 (
        echo [INFO] Phát hiện gói bị lỗi cấu trúc, đang cài lại từ requirements.txt...
        "%PYTHON_EXE%" -m pip install --force-reinstall -r requirements.txt
    )
    if errorlevel 1 (
        echo [LỖI] Cài đặt thư viện thất bại. Vui lòng kiểm tra kết nối mạng.
        pause
        exit /b 1
    )
) else (
    echo [2/3] Môi trường và thư viện đã sẵn sàng.
)

:: 7. Tự mở trình duyệt ngay khi server khởi động xong và chạy uvicorn
echo [3/3] Đang khởi động Dashboard tại %DASHBOARD_URL% ...
echo       (Giữ cửa sổ này mở khi sử dụng. Nhấn Ctrl+C hoặc đóng cửa sổ để dừng.)
echo.

start "" /b powershell -NoProfile -WindowStyle Hidden -Command "$u='%DASHBOARD_URL%/health'; for($i=0;$i -lt 30;$i++){ try { $r=Invoke-WebRequest -Uri $u -UseBasicParsing -TimeoutSec 2; if($r.StatusCode -eq 200){ Start-Process '%DASHBOARD_URL%'; break } } catch {}; Start-Sleep -Milliseconds 500 }"

"%PYTHON_EXE%" -m uvicorn app.main:app --host %APP_HOST% --port %APP_PORT%
set "EXIT_CODE=%ERRORLEVEL%"

echo.
if not "%EXIT_CODE%"=="0" (
    echo [LỖI] Server dừng đột ngột với mã lỗi %EXIT_CODE%.
) else (
    echo [INFO] Dashboard đã dừng.
)
pause
exit /b %EXIT_CODE%

:parse_env_line
set "KEY=%~1"
set "VAL=%~2"
if /i "%KEY%"=="APP_HOST" if not "%VAL%"=="" set "APP_HOST=%VAL%"
if /i "%KEY%"=="APP_PORT" if not "%VAL%"=="" set "APP_PORT=%VAL%"
goto :eof
