@echo off
echo 🚀 Logging into Docker Hub...
docker login

echo 🛠️ Building all images using Docker Compose...
docker compose --profile checks build

echo 📤 Pushing all images to Docker Hub...
docker compose --profile checks push

echo ✅ Done! Railway will automatically detect the new images and redeploy now.
pause