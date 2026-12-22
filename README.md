# F&O Paper Scanner (GitHub CSV + P&L Analytics)

यह application केवल paper trading और research के लिए है।
यह कोई guaranteed profit system नहीं है और live order place नहीं करता।

## Features

- **INDmoney / INDstocks Token Login**: पहले token से login, फिर full dashboard.
- **No SQL / No SQLite**: सभी signals और paper trades सीधे GitHub repository में CSV files (`data/signals_log.csv` और `data/paper_trades.csv`) में save होते हैं (local CSV backup के साथ).
- **Auto Signal Logging**: हर valid signal का live Entry, SL, TP1, TP2 automatically CSV में store होता है.
- **P&L Analysis**: Live LTP refresh, automatic SL/TP hit detection, manual close, win rate और total P&L dashboard.

## Installation

Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
streamlit run app.py
```

Linux/macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
streamlit run app.py
```

## GitHub CSV Setup

1. GitHub पर एक Personal Access Token (Fine-grained या Classic) बनाएं जिसमें repository का `Contents: Read and Write` permission हो।
2. `.env` (या Streamlit Cloud Secrets) में ये values डालें:
   - `GITHUB_TOKEN`
   - `GITHUB_REPO` (उदाहरण: `yourname/fno-paper-scanner`)
   - `GITHUB_BRANCH` (default: `main`)
3. यदि GitHub details खाली छोड़ते हैं, तो app local `data/*.csv` files में save करेगा।

## Important

- अपना INDstocks या GitHub token किसी को न भेजें।
- `.env` को GitHub पर upload न करें।
- यह application live order नहीं लगाती।
