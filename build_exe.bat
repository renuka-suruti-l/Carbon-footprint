@echo off
echo Building AI CPU Carbon Footprint Analyzer (--onedir for instant startup)...
pyinstaller --noconfirm --noconsole --onedir ^
    --name "CarbonFootprintAnalyzer" ^
    --icon "reference\WattSeal\resources\icon.ico" ^
    --collect-all codecarbon ^
    --collect-all customtkinter ^
    --exclude-module PyQt5 ^
    --exclude-module PyQt6 ^
    --exclude-module PySide2 ^
    --exclude-module PySide6 ^
    --exclude-module torch ^
    --exclude-module torchaudio ^
    --exclude-module torchvision ^
    --exclude-module tensorflow ^
    --exclude-module tensorboard ^
    --exclude-module cv2 ^
    --exclude-module pygame ^
    --exclude-module transformers ^
    --exclude-module diffusers ^
    --exclude-module ultralytics ^
    --exclude-module vtk ^
    --exclude-module cadquery ^
    --exclude-module OCP ^
    --exclude-module yt_dlp ^
    --exclude-module whisper ^
    --exclude-module spacy ^
    --exclude-module IPython ^
    --exclude-module jupyter ^
    --exclude-module notebook ^
    --exclude-module streamlit ^
    --exclude-module xgboost ^
    --exclude-module numba ^
    --exclude-module llvmlite ^
    --exclude-module sympy ^
    --exclude-module nltk ^
    main.py

if %ERRORLEVEL% NEQ 0 (
    echo Build failed!
    exit /b %ERRORLEVEL%
)
echo Build succeeded: dist\CarbonFootprintAnalyzer\CarbonFootprintAnalyzer.exe
