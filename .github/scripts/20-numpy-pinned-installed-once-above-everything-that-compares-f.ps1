$ErrorActionPreference = 'Stop'
python -m pip install --disable-pip-version-check --quiet 'numpy==2.2.1'
python -c "import numpy; print('numpy ' + numpy.__version__)"
