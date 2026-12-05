# 👁️ Smart Eye - FINAL Clean Version

Sirf zaroori files hain. Purana V1/V2/V3/V4 sab hata diya gaya hai.
Yahi files GitHub par daalo, purani files apne aap Replace ho jayengi.

## Main File
- `app.py` - Streamlit Cloud me isi ko chalao

## Kya hai isme?
- Main Page: Ek taraf SENSEX | Ek taraf NIFTY | Movement Score | Kitna Movement | Kitne % Chance | Best Strike Price
- Signal Fix: Market band ho to signal nahi banega. Score <55 ho to Telegram nahi jayega. Real Spot se Real Strike.
- Token: Ek baar daalo, 24 ghante Browser me save rahega.
- Report: Memory + History + P&L ek hi Page me. Entry / Target / SL baad me Edit kar sakte ho. Target diya to SL auto hatega, SL diya to Target auto hatega.
- Brain: Background me hamesha run, Market + News + GitHub Repo se seekhta rahega.

## Files (Sirf 15 files)
- app.py, data_engine.py, smart_eye.py, greeks.py, news_tracker.py, news_engine.py, brain.py, signal_memory.py, telegram_sender.py, token_storage.py, indmoney_autosave.py, indmoney_client.py, utils.py, requirements.txt, README.md

## Streamlit Secrets
```
TELEGRAM_TOKEN = "tumhara_token"
TELEGRAM_CHAT_ID = "tumhari_id"
GITHUB_TOKEN = "ghp_xxx"
GITHUB_REPO = "username/smart-eye-trader"
```

## IND Money Token
Main Page par daalo - 24 ghante ke liye Browser me save ho jayega.
