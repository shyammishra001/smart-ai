# ASTRA AI V7 Research Build

This is a separate paper-research scanner.

## Install

python -m pip install -r requirements.txt

## Run tests

python -m pytest -q

## Audit legacy results

python audit.py

## Start app

python -m streamlit run app.py

## Important

- No real order placement.
- No guaranteed prediction accuracy.
- No automatic use of old learned weights.
- Trading thresholds are experimental.
- Historical ML validation is separate from live scoring.
- The original project is not overwritten.
