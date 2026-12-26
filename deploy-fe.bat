@echo off
chcp 65001 >nul
set IMAGE_NAME=your-dockerhub-user/homematch-web:latest

echo Kiem tra dang nhap Docker Hub...
docker login

echo Dang dong goi container image cho Frontend (web)...
docker build -f web/Dockerfile -t %IMAGE_NAME% --build-arg HM_API_INTERNAL=http://api.railway.internal:8000 --build-arg HM_SALE_AI_INTERNAL=http://sale-ai.railway.internal:8100 .

if %errorlevel% neq 0 (
    echo Co loi xay ra khi build Frontend.
    pause
    exit /b %errorlevel%
)

echo Dang tai image Frontend len Docker Hub...
docker push %IMAGE_NAME%

if %errorlevel% neq 0 (
    echo Co loi xay ra khi tai image len Docker Hub.
    pause
    exit /b %errorlevel%
)

echo Hoan tat. Railway se tu dong cap nhat image moi hoac ban co the bam Deploy lai tren dashboard.
pause
