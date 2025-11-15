.PHONY: all test build clean

all: clean test build

build:
	.\.venv\Scripts\activate
	pyinstaller --onefile .\main.py

test: clean
	@set PYTHONPATH=%CD%
	@echo Running pytest...
	pytest

clean:
	@echo Cleaning pytest cache...
	rd /s /q .pytest_cache 2>nul || exit 0