# Rebuild the report: numbers, figures and PDF from the files under ../results/.
.PHONY: all figures clean
all:
	python3 build.py
figures:
	python3 build.py --no-pdf
clean:
	rm -rf build generated figures report.pdf lib/__pycache__ figs/__pycache__
