@echo off
REM Double-click to open the QIS dashboard in your browser (Windows).
cd /d "%~dp0"
if "%ANTHROPIC_API_KEY%"=="" (
  echo AI analyst: template mode. To let the model write, run once:  setx ANTHROPIC_API_KEY "your-key"
  echo and open a new window. The key is read from the environment and never stored by the tool.
) else (
  echo AI analyst: Anthropic API key found in the environment.
)
python -m streamlit run dashboard\app.py --server.headless false
pause
