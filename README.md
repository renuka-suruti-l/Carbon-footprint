# AI CPU Carbon Footprint Analyzer

<div align="center">

**Real-time hardware telemetry, per-application energy attribution, AI-powered anomaly detection, and audit-ready carbon reports for Windows desktops.**

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows-0078D4?logo=windows&logoColor=white)](https://www.microsoft.com/windows)
[![License](https://img.shields.io/badge/License-TBD-lightgrey)](#license)
[![Tests](https://img.shields.io/badge/Tests-unittest-success)](#running-tests)

</div>

---

## Overview

**AI CPU Carbon Footprint Analyzer** is a desktop application that estimates CPU and system power consumption, attributes energy use to running applications, and converts that usage into estimated carbon emissions.

The application combines:

- Hardware and process telemetry from `psutil`
- CPU TDP lookup and utilization-based power modeling
- Optional CodeCarbon emissions tracking
- Isolation Forest anomaly detection with a NumPy fallback
- Persistent SQLite history
- CSV and PDF report exports
- A modern `CustomTkinter` desktop interface

> **Note:** Power and carbon values are estimates. Actual power and emissions may vary by hardware, PSU efficiency, workload, battery state, environmental conditions, and grid data.

---

## Key Features

### Real-Time Monitoring

- Live CPU utilization and RAM usage
- Estimated CPU and wall power in watts
- Session energy consumption in watt-hours
- Estimated CO2-equivalent emissions
- Estimated electricity cost
- Continuous session uptime

### Per-Application Attribution

- Normalizes process CPU usage across logical cores
- Aggregates child processes by application name
- Displays per-app watts and estimated hourly CO2
- Stores application-level cumulative energy and emissions

### AI-Based Spike Detection

- Uses `IsolationForest` from `scikit-learn`
- Maintains a rolling 60-sample telemetry history
- Includes a pure-NumPy MAD/Z-score fallback
- Identifies sudden, unusual power or carbon spikes
- Generates concise insight messages for high-utilization events

### Reporting and History

- Local SQLite database for persistent telemetry
- Historical summary and hourly aggregation
- Audit-ready CSV export
- PDF summary with:
  - Processor and region details
  - Recorded sample count
  - Average and peak power
  - Total estimated emissions
  - Spike count
  - Top applications
  - Recent hourly breakdown

### Windows Packaging

- PyInstaller one-directory build
- Inno Setup installer script
- Desktop and Start Menu launch shortcuts
- Per-user settings and database storage

---

## Screenshots

The dashboard below was captured from the running Windows application during development. It shows live hardware telemetry, carbon and cost estimates, the rolling power/anomaly chart, and per-application power attribution.

![Live dashboard showing telemetry KPIs, power and anomaly charts, and application attribution](docs/screenshots/dashboard.png)

---

## Technology Stack

| Area | Technology |
|---|---|
| Language | Python 3.10+ |
| Desktop UI | CustomTkinter |
| System Telemetry | psutil |
| Power/Emission Estimation | NumPy, CodeCarbon |
| Anomaly Detection | scikit-learn Isolation Forest |
| Data Processing | Pandas |
| Charts | Matplotlib |
| Storage | SQLite |
| CSV Export | Pandas |
| PDF Export | FPDF2 |
| Packaging | PyInstaller, Inno Setup |

---

## Project Structure

```text
CarbonFootprintAnalyzer_GitHub_Source/
├── main.py                         # CustomTkinter application entry point
├── engine.py                       # Telemetry, power estimation, and anomaly detection
├── database.py                     # SQLite persistence and CSV/PDF exports
├── tests/
│   └── test_app.py                 # Engine, database, export, and integration tests
├── build_exe.bat                   # Windows PyInstaller build script
├── installer.iss                   # Inno Setup installer configuration
├── requirements.txt                # Python dependencies
├── .gitignore
└── README.md
```

---

## Getting Started

### Prerequisites

- Windows 10 or Windows 11
- Python 3.10 or newer
- `pip`
- Internet access for optional CodeCarbon initialization and package installation

For a source installation, verify Python:

```powershell
python --version
python -m pip --version
```

### 1. Clone the Repository

```powershell
git clone https://github.com/renuka-suruti-l/Carbon-footprint.git
cd Carbon-footprint
```

### 2. Create a Virtual Environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks script execution, allow activation for the current session:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

### 3. Install Dependencies

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### 4. Run the Application

```powershell
python main.py
```

---

## Running Tests

Run the complete unit test suite from the repository root:

```powershell
python -m unittest discover -s tests -v
```

The tests cover:

- CPU TDP lookup
- Non-linear power estimation
- Telemetry metric generation
- AI spike detection behavior
- SQLite persistence
- CSV export
- PDF export

---

## Configuration

The application stores settings in a local SQLite database:

- Windows: `%LOCALAPPDATA%\CarbonAnalyzerApp\carbon_history.db`
- macOS/Linux source mode: `~/.local/share/CarbonAnalyzerApp/carbon_history.db`

Supported configuration areas include:

- Grid region and carbon intensity
- PSU efficiency
- Electricity cost per kWh

Region presets include India, United States, United Kingdom, Germany, France, China, Brazil, Romania, and a global average.

---

## Building the Windows Application

### Build the PyInstaller Executable

From the repository root:

```powershell
.\build_exe.bat
```

The build output is:

```text
dist\CarbonFootprintAnalyzer\CarbonFootprintAnalyzer.exe
```

The build script requires a valid icon path and all dependencies to be installed in the active Python environment.

### Create the Windows Installer

1. Run `build_exe.bat`.
2. Install [Inno Setup 6](https://jrsoftware.org/isinfo.php).
3. Open `installer.iss` in the Inno Setup Compiler.
4. Compile the script.

The default installer filename configured by `installer.iss` is:

```text
dist\CarbonFootprintAnalyzer_Setup.exe
```

---

## Exported Reports

### CSV

CSV reports contain timestamped telemetry, CPU and RAM utilization, estimated power, CO2 delta, spike status, and AI status.

### PDF

PDF reports include processor details, region carbon intensity, telemetry summaries, top applications, and recent hourly aggregates.

---

## Estimation Method

The application estimates CPU power using a TDP-based non-linear utilization curve:

```text
P_idle  = 20% × TDP
P_peak  = 125% × TDP
P       = P_idle + (P_peak - P_idle) × utilization^1.6
```

Wall power is derived from estimated CPU power and PSU efficiency. Grid carbon emissions are calculated using the selected regional carbon-intensity value in gCO2e/kWh.

These estimates should not be treated as measurements from a calibrated power meter.

---

## Privacy and Data

- Telemetry is processed locally on the user's machine
- Historical data is stored in a local SQLite database
- No application telemetry is sent to a remote service by the core application
- Optional third-party dependencies may have their own data-handling behavior

Review the dependencies and CodeCarbon behavior before using the application in an environment with strict privacy requirements.

---

## Troubleshooting

### Python reports a missing module

Confirm that the virtual environment is activated and reinstall dependencies:

```powershell
python -m pip install -r requirements.txt
```

### Tkinter cannot start

Verify that the active Python installation includes Tkinter. Use an official Windows Python installation or recreate the environment with an installation that includes Tk/Tkinter support.

### PyInstaller build fails

- Run the build in the repository root
- Ensure `reference\WattSeal\resources\icon.ico` exists
- Update outdated packages:

```powershell
python -m pip install --upgrade pyinstaller codecarbon customtkinter
```

### Build output is blocked by antivirus software

Add the repository and `dist` directory to the antivirus scan exclusions temporarily, or distribute a signed installer in a production environment.

---

## Contributing

Contributions are welcome.

1. Fork the repository
2. Create a feature branch
3. Make focused, tested changes
4. Run the test suite
5. Open a pull request with a clear description and test evidence

Please keep changes scoped and follow the existing Python style and project structure.

---

## License

A license has not yet been specified. Add a `LICENSE` file before distributing the project publicly.

---

## Acknowledgements

- `psutil` for cross-platform system and process telemetry
- CodeCarbon for environmental impact measurement concepts
- CustomTkinter for the modern desktop interface
- scikit-learn for anomaly detection
- Matplotlib and FPDF2 for visualization and reporting
